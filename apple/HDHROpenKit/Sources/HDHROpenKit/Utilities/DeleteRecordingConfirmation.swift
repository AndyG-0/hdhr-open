import SwiftUI

extension View {
    /// Asks before deleting `pending`, so a mis-tap can't lose a recording.
    /// Setting `pending` shows the dialog; `onDelete` runs only on Delete.
    public func deleteRecordingConfirmation(
        for pending: Binding<HDHomeRunRecording?>,
        onDelete: @escaping (HDHomeRunRecording) -> Void
    ) -> some View {
        confirmationDialog(
            "Delete recording?",
            isPresented: Binding(
                get: { pending.wrappedValue != nil },
                set: {
                    if !$0 {
                        pending.wrappedValue = nil
                    }
                }
            ),
            titleVisibility: .visible,
            presenting: pending.wrappedValue
        ) { recording in
            Button("Delete", role: .destructive) {
                pending.wrappedValue = nil
                onDelete(recording)
            }
            Button("Keep", role: .cancel) {
                pending.wrappedValue = nil
            }
        } message: { recording in
            Text(recording.deleteConfirmationMessage)
        }
    }
}
