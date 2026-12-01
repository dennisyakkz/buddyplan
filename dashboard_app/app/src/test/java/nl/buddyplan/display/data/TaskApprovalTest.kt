package nl.buddyplan.display.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** REQ-DSH-022, REQ-DSH-026: tasks waiting for approval on the wall tablet. */
class TaskApprovalTest {
    private fun todo(completed: Boolean = false, waiting: Boolean = false) =
        TodoItem(id = "1", title = "Tafel dekken", description = "", icon = "default",
            completed = completed, waiting_for_approval = waiting)

    @Test
    fun waitingTaskIsNeitherDoneNorOpen() {
        assertEquals(TodoState.Waiting, TaskApprovalUi.state(todo(waiting = true)))
        assertEquals(TodoState.Open, TaskApprovalUi.state(todo()))
        assertEquals(TodoState.Done, TaskApprovalUi.state(todo(completed = true)))
        // Approved: done wins over a stale waiting flag
        assertEquals(TodoState.Done, TaskApprovalUi.state(todo(completed = true, waiting = true)))
    }

    @Test
    fun waitingTaskHasNoDoneButton() {
        assertFalse(TaskApprovalUi.offersDoneButton(todo(waiting = true)))
        assertFalse(TaskApprovalUi.offersDoneButton(todo(completed = true)))
        assertTrue(TaskApprovalUi.offersDoneButton(todo()))
    }

    @Test
    fun approvalMessageAfterCompleting() {
        assertEquals(CompletionResult.Waiting, TaskApprovalUi.resultOf("waiting"))
        assertEquals(CompletionResult.Done, TaskApprovalUi.resultOf("done"))
        assertEquals(CompletionResult.Done, TaskApprovalUi.resultOf(null)) // an older backend
        assertEquals("De taak wordt na bevestiging afgemeld", TaskApprovalUi.messageAfter(CompletionResult.Waiting))
        assertNull(TaskApprovalUi.messageAfter(CompletionResult.Done))
    }
}
