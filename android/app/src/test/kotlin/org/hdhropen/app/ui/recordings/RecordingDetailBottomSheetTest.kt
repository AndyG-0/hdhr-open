package org.hdhropen.app.ui.recordings

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import io.mockk.*
import org.hdhropen.app.ui.screens.recordings.RecordingDetailBottomSheet
import org.hdhropen.app.ui.theme.HDHROpenTheme
import org.hdhropen.kit.models.HDHomeRunRecording
import org.hdhropen.kit.viewmodels.RecordingsViewModel
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class RecordingDetailBottomSheetTest {

    @get:Rule
    val composeTestRule = createComposeRule()

    private val recording = HDHomeRunRecording(
        recordingId = "rec-1",
        title = "Doctor Who",
        episodeTitle = "Blink",
        recordEnd = 1.0,
        provider = "builtin",
        isProtected = true
    )

    private fun show(viewModel: RecordingsViewModel) {
        composeTestRule.setContent {
            HDHROpenTheme {
                RecordingDetailBottomSheet(
                    recording = recording,
                    recordingsViewModel = viewModel,
                    onDismiss = {},
                    onPlay = {}
                )
            }
        }
    }

    @Test
    fun deleteAsksFirstAndKeepCancels() {
        val viewModel = mockk<RecordingsViewModel>(relaxed = true)
        show(viewModel)

        composeTestRule.onNodeWithText("Delete Recording").performScrollTo().performClick()

        composeTestRule.onNodeWithText("Delete recording?").assertExists()
        composeTestRule.onNodeWithText(recording.deleteConfirmationMessage).assertExists()
        composeTestRule.onNodeWithText("Keep").performClick()

        composeTestRule.onNodeWithText("Delete recording?").assertDoesNotExist()
        coVerify(exactly = 0) { viewModel.deleteRecording(any()) }
    }

    @Test
    fun deleteRunsAfterConfirming() {
        val viewModel = mockk<RecordingsViewModel>(relaxed = true)
        show(viewModel)

        composeTestRule.onNodeWithText("Delete Recording").performScrollTo().performClick()
        composeTestRule.onNodeWithText("Delete").performClick()

        composeTestRule.waitForIdle()
        coVerify(exactly = 1) { viewModel.deleteRecording(recording) }
    }

    @Test
    fun showsTheReleaseYearForAMovie() {
        val movie = recording.copy(title = "The Addams Family", episodeTitle = null, originalAirDate = "662688000", categoryType = "movies")
        composeTestRule.setContent {
            HDHROpenTheme {
                RecordingDetailBottomSheet(
                    recording = movie,
                    recordingsViewModel = mockk(relaxed = true),
                    onDismiss = {},
                    onPlay = {}
                )
            }
        }

        composeTestRule.onNodeWithText("Released 1991").assertExists()
    }

    @Test
    fun namesTheTeamAGameWasRecordedFor() {
        val game = recording.copy(title = "NFL Football", ruleTitle = "Arizona Cardinals", ruleSource = "sports_team")
        composeTestRule.setContent {
            HDHROpenTheme {
                RecordingDetailBottomSheet(
                    recording = game,
                    recordingsViewModel = mockk(relaxed = true),
                    onDismiss = {},
                    onPlay = {}
                )
            }
        }

        composeTestRule.onNodeWithText("Recorded for Arizona Cardinals").assertExists()
    }
}
