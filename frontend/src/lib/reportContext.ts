import type { ReportRecord, TaskResponse } from '../types/api';

type ReportApi = {
  listReports: () => Promise<ReportRecord[]>;
  createReportFromTask: (body: { task_id: string; name: string; file_format: 'xlsx' }) => Promise<ReportRecord>;
};

export async function resolveConversationReport(task: TaskResponse | null | undefined, reportsApi: ReportApi): Promise<ReportRecord> {
  if (!task || task.status !== 'completed') {
    throw new Error('There is no completed report in this conversation. Run the report you want to share first.');
  }
  const reports = (await reportsApi.listReports()).filter(report => report.task_id === task.id);
  if (reports.length > 1) {
    throw new Error('This task has multiple report files. Select the exact file in Report Studio before sharing.');
  }
  if (reports.length === 1) return reports[0];
  // Extraction tasks have results before a Report Studio file exists. Generate
  // the attachment from this exact task rather than using another task's file.
  const name = (task.instruction.split('\n\nConversation context:', 1)[0] || 'Conversation report').slice(0, 120);
  const report = await reportsApi.createReportFromTask({ task_id: task.id, name, file_format: 'xlsx' });
  if (report.task_id !== task.id) throw new Error('The generated report does not match this conversation. Sharing was stopped.');
  return report;
}
