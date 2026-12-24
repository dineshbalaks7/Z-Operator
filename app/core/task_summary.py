"""Customer-facing summaries shared by conversation creation and task completion."""
def task_summary_text(task):
    if task.clarification_question:
        return task.clarification_question
    if task.status == 'pending':
        return 'Request received. Preparing to run…'
    if task.status == 'awaiting_approval':
        return 'I prepared this action and paused for your approval before continuing.'
    if task.status == 'completed':
        extractions = getattr(task, 'extractions', [])
        if extractions:
            latest = max(extractions, key=lambda item: item.extracted_at)
            count = len(latest.rows_json)
            if not count:
                return 'No matching records found.'
            ranking = latest.metadata_json or {}
            if ranking.get('ranking_verified'):
                return f"Found {count} enquiries, ranked by {ranking['sort_column']} from highest to lowest. See the results below."
            return f'Found {count} matching records. See the results below.'
        summary = (task.intent_json or {}).get('summary')
        return f'Done — {summary}.' if summary else 'Task completed and verified.'
    if task.status == 'cancelled':
        return 'Task stopped.'
    if task.error_message:
        return task.error_message
    return f'Task status: {task.status.replace("_", " ") }.'
