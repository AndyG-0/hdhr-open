import Foundation
import Security

@MainActor
public final class AuthManager: ObservableObject {
    @Published public private(set) var currentUser: CurrentUser?
    @Published public private(set) var profiles: [UserProfile] = []
    @Published public private(set) var isLoading = false
    @Published public private(set) var authError: String?

    /// A stored session couldn't be checked, so it's neither restored nor rejected.
    private var restoreInterrupted = false

    private let apiClient: APIClient
    private let tokenKey = "org.hdhropen.client.bearerToken"
    private let userIdKey = "org.hdhropen.client.userId"
    private let deviceIdKey = "org.hdhropen.client.deviceId"

    public init(apiClient: APIClient) {
        self.apiClient = apiClient
    }

    public var isAuthenticated: Bool {
        currentUser != nil
    }

    public func restoreSession() async {
        if let storedDeviceId = loadKeychainString(key: deviceIdKey) {
            await apiClient.setDeviceId(storedDeviceId)
        }
        await registerDeviceIfNeeded()

        await restoreUser()
    }

    private func restoreUser() async {
        restoreInterrupted = false
        guard let token = loadKeychainString(key: tokenKey) else {
            return
        }

        await apiClient.setBearerToken(token)
        do {
            let user = try await apiClient.getCurrentUser()
            currentUser = user
            Log.auth.info("Restored session for user: \(user.name) (\(user.id))")
        } catch APIError.unauthorized {
            // Unless the user logged in again while the request was running.
            guard loadKeychainString(key: tokenKey) == token else { return }
            Log.auth.warning("Stored session is no longer valid, clearing token")
            clearKeychain(key: tokenKey)
            await apiClient.setBearerToken(nil)
        } catch {
            // The server may just be unreachable, so the token is kept for the
            // next attempt (see fetchProfiles).
            guard loadKeychainString(key: tokenKey) == token else { return }
            Log.auth.warning("Session restore failed, will retry: \(error.localizedDescription)")
            restoreInterrupted = true
            await apiClient.setBearerToken(nil)
        }
    }

    /// The backend keys every login attempt off a device cookie (`get_current_device`
    /// never auto-provisions one), so a device must be registered before login can
    /// ever succeed. Idempotent server-side — safe to call on every launch and every
    /// server-address change, not just the first time.
    @discardableResult
    public func registerDeviceIfNeeded() async -> Bool {
        do {
            let result = try await apiClient.registerDevice()
            if !saveKeychainString(key: deviceIdKey, value: result.id) {
                Log.auth.warning("Device ID registered but could not be persisted to Keychain; will re-register on next launch.")
            }
            await apiClient.setDeviceId(result.id)
            return true
        } catch {
            Log.auth.warning("Device registration failed: \(error.localizedDescription)")
            return false
        }
    }

    public func fetchProfiles() async {
        isLoading = true
        authError = nil
        do {
            let list = try await apiClient.listProfiles()
            profiles = list
            if restoreInterrupted {
                await restoreUser()
            }
        } catch {
            authError = error.localizedDescription
            Log.auth.error("Failed to load profiles: \(error.localizedDescription)")
        }
        isLoading = false
    }

    public func login(user: UserProfile, pin: String?, deviceName: String = "Apple TV Client") async throws {
        isLoading = true
        authError = nil
        defer { isLoading = false }

        // Guarantee that device registration has been attempted before sending login request
        let hasDeviceId = await apiClient.currentDeviceId() != nil
        if !hasDeviceId {
            _ = await registerDeviceIfNeeded()
        }

        do {
            let loggedInUser = try await apiClient.login(userId: user.id, pin: pin, tokenName: deviceName)
            if let token = loggedInUser.token {
                guard saveKeychainString(key: tokenKey, value: token) else {
                    throw APIError.keychainError("Logged in, but failed to securely save your credentials. Please try again.")
                }
                await apiClient.setBearerToken(token)
            }
            restoreInterrupted = false
            currentUser = loggedInUser
            Log.auth.info("Successfully logged in as \(loggedInUser.name)")
        } catch let APIError.unauthorized(detail) where detail.lowercased().contains("device") {
            Log.auth.warning("Login failed due to unregistered device, auto-registering and retrying...")
            let registered = await registerDeviceIfNeeded()
            if registered {
                let loggedInUser = try await apiClient.login(userId: user.id, pin: pin, tokenName: deviceName)
                if let token = loggedInUser.token {
                    guard saveKeychainString(key: tokenKey, value: token) else {
                        throw APIError.keychainError("Logged in, but failed to securely save your credentials. Please try again.")
                    }
                    await apiClient.setBearerToken(token)
                }
                restoreInterrupted = false
                currentUser = loggedInUser
                Log.auth.info("Successfully logged in as \(loggedInUser.name) after auto-registration")
                return
            }
            authError = detail
            throw APIError.unauthorized(detail)
        } catch {
            authError = error.localizedDescription
            throw error
        }
    }

    public func logout() async {
        restoreInterrupted = false
        do {
            try await apiClient.logout()
        } catch {
            Log.auth.debug("Server logout returned: \(error.localizedDescription)")
        }
        clearKeychain(key: tokenKey)
        await apiClient.setBearerToken(nil)
        currentUser = nil
    }

    // MARK: - Keychain Helpers

    @discardableResult
    private func saveKeychainString(key: String, value: String) -> Bool {
        guard let data = value.data(using: .utf8) else { return false }
        clearKeychain(key: key)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccount as String: key,
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]
        let status = SecItemAdd(query as CFDictionary, nil)
        guard status == errSecSuccess else {
            Log.auth.error("Keychain save failed for key \(key, privacy: .public) with status \(status)")
            authError = "Failed to securely save credentials (Keychain error \(status))."
            return false
        }
        return true
    }

    private func loadKeychainString(key: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccount as String: key,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var dataTypeRef: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &dataTypeRef)
        guard status == errSecSuccess, let data = dataTypeRef as? Data else {
            if status != errSecSuccess, status != errSecItemNotFound {
                Log.auth.error("Keychain load failed for key \(key, privacy: .public) with status \(status)")
            }
            return nil
        }
        return String(data: data, encoding: .utf8)
    }

    private func clearKeychain(key: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccount as String: key
        ]
        let status = SecItemDelete(query as CFDictionary)
        if status != errSecSuccess, status != errSecItemNotFound {
            Log.auth.error("Keychain delete failed for key \(key, privacy: .public) with status \(status)")
        }
    }
}
