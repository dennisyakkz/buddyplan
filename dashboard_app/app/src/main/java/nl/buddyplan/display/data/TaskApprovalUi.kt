package nl.buddyplan.display.data

/** How a task shows on the wall tablet when completion needs approval (REQ-DSH-022, REQ-DSH-026). */
enum class TodoState { Open, Waiting, Done }

object TaskApprovalUi {
    const val WAITING_LABEL = "Wacht op bevestiging"
    const val WAITING_MESSAGE = "Deze taak wacht op bevestiging."
    const val AFTER_REPORT_MESSAGE = "De taak wordt na bevestiging afgemeld"

    fun state(item: TodoItem): TodoState = when {
        item.completed -> TodoState.Done
        item.waiting_for_approval -> TodoState.Waiting
        else -> TodoState.Open
    }

    /** Only an open task can be ticked off; a waiting one cannot be approved on the tablet. */
    fun offersDoneButton(item: TodoItem): Boolean = state(item) == TodoState.Open

    fun resultOf(status: String?): CompletionResult =
        if (status == "waiting") CompletionResult.Waiting else CompletionResult.Done

    /** The toast after tapping 'done', or null when nothing needs saying. */
    fun messageAfter(result: CompletionResult): String? = when (result) {
        CompletionResult.Done -> null
        CompletionResult.Waiting -> AFTER_REPORT_MESSAGE
        CompletionResult.NotAllowed -> "Je mag deze taak niet afvinken."
        CompletionResult.Failed -> "Afvinken is niet gelukt. Probeer het later opnieuw."
    }
}
