import SwiftUI
import ViewInspector
import XCTest
@testable import HDHROpenKit

final class DeleteRecordingConfirmationTests: XCTestCase {
    func testDialogDeletesThePendingRecordingOnlyOnDelete() throws {
        var deleted: HDHomeRunRecording?
        let recording = HDHomeRunRecording(recordingId: "1", title: "Doctor Who", episodeTitle: "Blink")
        let view = Text("List").deleteRecordingConfirmation(for: .constant(recording)) { deleted = $0 }

        let dialog = try view.inspect().text().confirmationDialog()
        XCTAssertEqual(try dialog.title().string(), "Delete recording?")
        XCTAssertEqual(try dialog.message().text().string(), recording.deleteConfirmationMessage)
        XCTAssertNil(deleted)

        try dialog.actions().find(button: "Delete").tap()
        XCTAssertEqual(deleted?.recordingId, "1")
    }

    func testDialogIsHiddenWithoutAPendingRecording() throws {
        let view = Text("List").deleteRecordingConfirmation(for: .constant(nil)) { _ in }

        XCTAssertThrowsError(try view.inspect().text().confirmationDialog().actions().find(button: "Delete"))
    }
}
