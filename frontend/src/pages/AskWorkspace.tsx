import React, { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  ArrowUp,
  Paperclip,
  Workflow as WorkflowIcon,
  Globe,
  PanelRightOpen,
  Download,
  CheckCircle2,
  XCircle,
  Clock,
  ChevronDown,
  ChevronRight,
  ShieldCheck,
  Sparkles,
  Loader2,
  Table2,
  Zap,
  X,
  Mic,
  MicOff,
  MessageSquarePlus,
  History,
  Trash2,
} from 'lucide-react';
import type {
  CompileSuggestion,
  ConversationMessage,
  ConversationSummary,
  TaskEvent,
  TaskResponse,
  TaskReview,
  UploadRecord,
  Workflow,
} from '../types/api';
import { api, downloadAuthenticatedBlob, subscribeTaskEvents } from '../lib/api';
import { resolveConversationReport } from '../lib/reportContext';
import { BrowserPreviewPane } from '../components/BrowserPreviewPane';
import { SavingsBadge } from '../components/SavingsBadge';
import { Button, LoadingBar, SkeletonRows, StatusBadge } from '../components/ui/Glass';
import { useToast } from '../context/ToastContext';
import { useVoiceInput } from '../hooks/useVoiceInput';

const SUGGESTIONS = [
  'Open the CRM, retrieve all pending enquiries and generate an Excel report.',
  'Open the CRM and show all new leads.',
  'Open the CRM and list all qualified enquiries.',
  'Open the CRM and show all customers.',
];

export function AskWorkspace({
  workflows,
  onApprovalsChanged,
  onNavigateToReports,
  onNavigateToWorkflows,
  startFresh = false,
  onNewConversation,
}: {
  workflows: Workflow[];
  onApprovalsChanged: () => void;
  onNavigateToReports: () => void;
  onNavigateToWorkflows?: () => void;
  startFresh?: boolean;
  onNewConversation?: () => void;
}) {
  const toast = useToast();
  const [prompt, setPrompt] = useState('');
  const [targetUrl, setTargetUrl] = useState('');
  const [showUrlField, setShowUrlField] = useState(false);
  const [selectedWorkflowId, setSelectedWorkflowId] = useState<string>('');
  const [showWfMenu, setShowWfMenu] = useState(false);
  const [workflowParams, setWorkflowParams] = useState<Record<string, any>>({});
  useEffect(() => {
    const wf = workflows.find(w => w.id === selectedWorkflowId);
    setWorkflowParams(Object.fromEntries((wf?.parameters_schema_json || []).map(p => [p.name, p.default ?? ''])));
  }, [selectedWorkflowId]);
  const [attachedUpload, setAttachedUpload] = useState<UploadRecord | null>(null);
  const [uploading, setUploading] = useState(false);

  // Persistent conversation history & memory state
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [showHistoryMenu, setShowHistoryMenu] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [downloadingExcel, setDownloadingExcel] = useState(false);
  const [approvalBusyId, setApprovalBusyId] = useState<string | null>(null);

  const [activeTask, setActiveTask] = useState<TaskResponse | null>(null);
  const [savingWorkflow, setSavingWorkflow] = useState(false);
  const [savedTaskIds, setSavedTaskIds] = useState<string[]>([]);
  const [workflowName, setWorkflowName] = useState('');
  const [compileSuggestions, setCompileSuggestions] = useState<CompileSuggestion[]>([]);
  const [compilingFp, setCompilingFp] = useState<string | null>(null);
  const [dismissedFps, setDismissedFps] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem('zop_compiler_dismissed');
      return raw ? JSON.parse(raw) : [];
    } catch {
      return [];
    }
  });
  const [review, setReview] = useState<TaskReview | null>(null);
  const [liveEvents, setLiveEvents] = useState<TaskEvent[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const executionRequestRef = useRef(false);
  const cancelRequestedRef = useRef(false);
  const [expandedStep, setExpandedStep] = useState<number | null>(null);
  const [showTechDetails, setShowTechDetails] = useState(false);
  const [showExtractionTable, setShowExtractionTable] = useState(true);

  // Resizable right Browser Studio panel
  const [studioOpen, setStudioOpen] = useState(true);
  const [studioExpanded, setStudioExpanded] = useState(false);
  const [studioWidthPct, setStudioWidthPct] = useState(40);
  const containerRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const scrollEndRef = useRef<HTMLDivElement>(null);
  const draggingRef = useRef(false);
  const basePromptRef = useRef('');

  const voice = useVoiceInput({
    onTranscript: (fullSessionText) => {
      const prefix = basePromptRef.current;
      const merged = [prefix, fullSessionText].filter(Boolean).join(' ').trim();
      setPrompt(merged);
    },
    onError: (msg) => toast.push('Voice input', 'error', msg),
  });

  const refreshReview = async (taskId: string) => {
    try {
      const r = await api.reviewTask(taskId);
      setActiveTask(r.task);
      setReview(r);
      setMessages((prev) =>
        prev.map((m) => (m.task_id === taskId ? { ...m, task: r.task } : m)),
      );
      onApprovalsChanged();
    } catch {
      // ignore transient
    }
  };

  const openConversation = async (convId: string) => {
    try {
      const detail = await api.getConversation(convId);
      setActiveConvId(detail.id);
      setMessages(detail.messages);
      setShowHistoryMenu(false);
      setShowTechDetails(false);
      const lastTaskMsg = [...detail.messages].reverse().find((m) => m.task_id && m.task);
      if (lastTaskMsg?.task_id) {
        setActiveTask(lastTaskMsg.task);
        const r = await api.reviewTask(lastTaskMsg.task_id);
        setReview(r);
      } else {
        setActiveTask(null);
        setReview(null);
      }
    } catch (err: any) {
      toast.push('Could not load conversation', 'error', err?.message);
    }
  };

  const loadConversations = async (autoOpenLatest = false) => {
    setHistoryLoading(true);
    try {
      const list = await api.listConversations();
      setConversations(list);
      if (autoOpenLatest && list.length > 0 && !activeConvId) {
        await openConversation(list[0].id);
      }
    } catch {
      // silent on initial load
    } finally {
      setHistoryLoading(false);
    }
  };

  const loadCompileSuggestions = async () => {
    try {
      setCompileSuggestions(await api.getCompilerSuggestions(2, 5));
    } catch {
      // silent on initial load
    }
  };

  useEffect(() => {
    loadConversations(!startFresh);
    loadCompileSuggestions();
  }, []);

  const handleDismissSuggestion = (fp: string) => {
    const next = Array.from(new Set([...dismissedFps, fp]));
    setDismissedFps(next);
    try {
      localStorage.setItem('zop_compiler_dismissed', JSON.stringify(next));
    } catch {
      // ignore storage quota errors
    }
  };

  const handleCompileSuggestion = async (s: CompileSuggestion) => {
    setCompilingFp(s.prompt_fingerprint);
    try {
      const compiled = await api.compileSkill({
        task_id: s.source_task_id,
        name: s.suggested_name,
        upgrade_to_api: true,
      });
      setCompileSuggestions((prev) => prev.filter((item) => item.prompt_fingerprint !== s.prompt_fingerprint));
      onApprovalsChanged();
      const modeText = compiled.compiler?.mode === 'zcrm_direct_api' ? 'Direct REST API' : 'Zero-AI Browser Replay';
      toast.push(`Compiled "${compiled.name}"`, 'success', `${modeText} · 0 LLM tokens per run.`);
    } catch (err: any) {
      toast.push('Compile failed', 'error', err?.message);
    } finally {
      setCompilingFp(null);
    }
  };

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length, submitting]);

  useEffect(() => {
    if (!activeTask?.id || activeTask.id.startsWith('optimistic-')) return;
    if (['completed', 'failed', 'cancelled'].includes(activeTask.status)) return;
    const unsub = subscribeTaskEvents(activeTask.id, (evt) => {
      setLiveEvents((prev) => [...prev.slice(-30), evt]);
      if (!executionRequestRef.current && ['task_completed', 'task_failed', 'task_cancelled', 'approval_required', 'task_paused'].includes(evt.event)) {
        refreshReview(activeTask.id);
      }
    });
    return unsub;
  }, [activeTask?.id, activeTask?.status]);

  const handleNewChat = () => {
    setActiveConvId(null);
    setMessages([]);
    setActiveTask(null);
    setReview(null);
    setLiveEvents([]);
    setShowHistoryMenu(false);
    setShowTechDetails(false);
    setPrompt('');
    onNewConversation?.();
  };

  const handleDeleteConversation = async (convId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await api.deleteConversation(convId);
      setConversations((prev) => prev.filter((c) => c.id !== convId));
      if (activeConvId === convId) {
        handleNewChat();
      }
      toast.push('Conversation deleted', 'info');
    } catch (err: any) {
      toast.push('Could not delete conversation', 'error', err?.message);
    }
  };

  const handleResizeStart = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    draggingRef.current = true;
  };

  const handleResizeMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current || !containerRef.current) return;
    const rect = containerRef.current.getBoundingClientRect();
    const pct = ((rect.right - e.clientX) / rect.width) * 100;
    setStudioWidthPct(Math.max(28, Math.min(58, pct)));
  };

  const handleResizeEnd = () => {
    draggingRef.current = false;
  };

  const handleAttachFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    try {
      const rec = await api.uploadSpreadsheet(file, {
        workflow_id: selectedWorkflowId || undefined,
      });
      setAttachedUpload(rec);
      toast.push(`Attached ${rec.safe_filename}`, 'success', `${rec.valid_count} valid rows parsed.`);
    } catch (err: any) {
      toast.push('File upload failed', 'error', err?.message);
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleSubmit = async (overrideInstruction?: string, overrideUrl?: string) => {
    if (voice.listening) voice.stop();
    const rawText = (overrideInstruction ?? prompt).trim();
    const effectiveUrl = (overrideUrl ?? targetUrl).trim();
    if (!rawText && !selectedWorkflowId) return;

    // Capture this conversation's source before clearing the execution panel.
    const sourceTask = activeTask ?? [...messages].reverse().find(message => message.task)?.task;
    const prevReview = review;
    const prevTask = activeTask;
    setSubmitting(true);
    executionRequestRef.current = true;
    cancelRequestedRef.current = false;
    setActiveTask(null);
    setReview(null);
    setLiveEvents([]);
    setShowWfMenu(false);
    setShowTechDetails(false);
    setPrompt('');

    const optimisticUserMsg: ConversationMessage = {
      id: `optimistic-u-${Date.now()}`,
      conversation_id: activeConvId || 'pending',
      role: 'user',
      content: rawText || `Run workflow: ${workflows.find((w) => w.id === selectedWorkflowId)?.name || ''}`,
      task_id: null,
      task: null,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUserMsg]);

    try {
      // Cost-to-Zero fast path: check compiled Zero-AI skills BEFORE calling the routing LLM!
      let matchedCompiledSkill: Workflow | null = null;
      if (!selectedWorkflowId && !overrideInstruction) {
        try {
          const match = await api.matchCompiledSkill(rawText);
          if (match.matched && match.workflow) {
            matchedCompiledSkill = match.workflow;
          }
        } catch {
          // fall through to normal routing if matcher fails
        }
      }

      // Let Groq LLM choose the execution path (email / telegram / whatsapp / rank_table / browser_task)
      const prevExt = prevReview?.extractions?.[0];
      if (!matchedCompiledSkill && !overrideInstruction && !selectedWorkflowId) {
        let contacts: Array<{ name: string; role: string; email: string; whatsapp: string; telegram_chat_id?: string }> = [];
        try {
          const saved = localStorage.getItem('zop_team_contacts');
          if (saved) contacts = JSON.parse(saved);
        } catch {
          // ignore invalid contacts
        }
        const lastAssistant = [...messages].reverse().find((m) => m.role === 'assistant' && m.content?.trim());
        const recentTurns = messages
          .slice(-6)
          .filter((m) => m.content?.trim())
          .map((m) => `${m.role}: ${m.content.trim().slice(0, 220)}`);
        const decision = await api
          .routeInstruction({
            message: rawText,
            has_extraction: Boolean(prevExt && prevExt.rows_json?.length > 0),
            columns: prevExt?.columns_json || [],
            row_count: prevExt?.rows_json?.length || 0,
            last_assistant_message: lastAssistant?.content || '',
            source_instruction: sourceTask?.instruction || '',
            recent_turns: recentTurns,
            team_contacts: contacts,
          })
          .catch(() => ({
            action: 'browser_task' as const,
            recipient_name: '',
            recipient_value: '',
            subject: '',
            body: '',
            date_filter: '',
            date_column: '',
            column_filters: {} as Record<string, string>,
            rank_by: '',
            rank_direction: 'desc' as const,
            rank_limit: null,
            reason: 'route fallback',
          }));

        if (decision.action === 'ask_clarification' && decision.body?.trim()) {
          // Preserve extracted table on screen so the follow-up turn can rank/filter it!
          setActiveTask(prevTask);
          setReview(prevReview);
          setMessages((prev) => [
            ...prev,
            {
              id: `clarify-a-${Date.now()}`,
              conversation_id: activeConvId || 'clarify',
              role: 'assistant',
              content: decision.body.trim(),
              task_id: null,
              task: null,
              created_at: new Date().toISOString(),
            },
          ]);
          return;
        }

        const dateFilterStr = decision.date_filter?.trim() || '';
        const colFilters = decision.column_filters && Object.keys(decision.column_filters).length > 0 ? decision.column_filters : null;
        if (decision.action === 'filter_table' && prevExt && prevExt.rows_json?.length > 0 && (dateFilterStr || colFilters)) {
          const filtered = colFilters
            ? await api.filterTableRows({
                columns: prevExt.columns_json || Object.keys(prevExt.rows_json[0]),
                rows: prevExt.rows_json,
                column_filters: colFilters,
                date_filter: dateFilterStr || undefined,
                date_column: decision.date_column?.trim() || undefined,
              })
            : await api.filterTableByDate({
                columns: prevExt.columns_json || Object.keys(prevExt.rows_json[0]),
                rows: prevExt.rows_json,
                date_filter: dateFilterStr,
                date_column: decision.date_column?.trim() || undefined,
              });
          const nextExt = {
            ...prevExt,
            rows_json: filtered.rows,
            deduped_row_count: filtered.deduped_row_count,
            metadata_json: {
              ...(prevExt.metadata_json || {}),
              ...(dateFilterStr ? { date_filter: filtered.date_filter_meta } : {}),
              ...(colFilters && 'column_filter_meta' in filtered ? { column_filter: filtered.column_filter_meta } : {}),
            },
          };
          setActiveTask(prevTask);
          setReview({
            ...prevReview,
            extractions: [nextExt],
          });
          setShowExtractionTable(true);
          const descParts: string[] = [];
          if (colFilters) {
            descParts.push(Object.entries(colFilters).map(([k, v]) => `${k} = ${v}`).join(', '));
          }
          if (dateFilterStr) {
            const colName = filtered.date_filter_meta?.column || 'Created';
            const rangeText = filtered.date_filter_meta?.start_date
              ? `${filtered.date_filter_meta.start_date} to ${filtered.date_filter_meta.end_date}`
              : dateFilterStr;
            descParts.push(`${colName} (${rangeText})`);
          }
          setMessages((prev) => [
            ...prev,
            {
              id: `filter-a-${Date.now()}`,
              conversation_id: activeConvId || 'followup',
              role: 'assistant',
              content: `Filtered the ${filtered.raw_row_count} extracted records by ${descParts.join(' and ')} — ${filtered.deduped_row_count} matching record(s).`,
              task_id: null,
              task: null,
              created_at: new Date().toISOString(),
            },
          ]);
          return;
        }

        const isLocalRank =
          decision.action === 'rank_table' ||
          decision.action === 'send_telegram' ||
          decision.action === 'send_email' ||
          decision.action === 'send_whatsapp' ||
          (decision.action === 'browser_task' &&
            Boolean(decision.rank_limit) &&
            /\b(of\s+those|from\s+those|rank\s+those|among\s+those|these\s+records|those\s+(?:leads|enquiries|records|rows|customers))\b/i.test(rawText));

        let activeExt = prevExt;
        let rankedSummaryText = '';
        if (isLocalRank && decision.rank_limit && prevExt && prevExt.rows_json?.length > 0) {
          const limit = Math.max(1, Math.min(Number(decision.rank_limit) || 5, prevExt.rows_json.length));
          const isAsc = decision.rank_direction === 'asc';
          const parseNum = (v: any): number => {
            if (typeof v === 'number') return v;
            const cleaned = String(v ?? '').replace(/[^0-9.\-]/g, '');
            const n = parseFloat(cleaned);
            return Number.isFinite(n) ? n : NaN;
          };
          const parseDateMs = (v: any): number => {
            const s = String(v ?? '').trim();
            if (!s || s === '—') return NaN;
            const t = Date.parse(s);
            return Number.isFinite(t) ? t : NaN;
          };
          const cols = prevExt.columns_json || Object.keys(prevExt.rows_json[0]);
          const wanted = (decision.rank_by || '').trim().toLowerCase();
          let sortCol =
            (wanted && cols.find((c) => c.toLowerCase() === wanted || c.toLowerCase().includes(wanted))) ||
            '';
          if (!sortCol && /date|created|recent|new|old|time/.test(wanted)) {
            sortCol = cols.find((c) => /\b(created|date|added|contacted)\b/i.test(c)) || '';
          }
          if (!sortCol) {
            sortCol =
              cols.find((c) => /\b(value|amount|total|revenue|price|cost|deal|budget)\b/i.test(c)) ||
              cols.find((c) => prevExt.rows_json.some((r: any) => String(r[c] ?? '').includes('$') || !Number.isNaN(parseNum(r[c])))) ||
              cols[0] ||
              '';
          }
          const isDateCol = /\b(created|date|added|contacted)\b/i.test(sortCol);
          const sorted = [...prevExt.rows_json];
          if (sortCol) {
            sorted.sort((a: any, b: any) => {
              if (isDateCol) {
                const da = parseDateMs(a[sortCol]);
                const db = parseDateMs(b[sortCol]);
                if (Number.isNaN(da) && Number.isNaN(db)) return 0;
                if (Number.isNaN(da)) return 1;
                if (Number.isNaN(db)) return -1;
                return isAsc ? da - db : db - da;
              }
              const na = parseNum(a[sortCol]);
              const nb = parseNum(b[sortCol]);
              if (!Number.isNaN(na) && !Number.isNaN(nb)) {
                return isAsc ? na - nb : nb - na;
              }
              return isAsc
                ? String(a[sortCol] ?? '').localeCompare(String(b[sortCol] ?? ''))
                : String(b[sortCol] ?? '').localeCompare(String(a[sortCol] ?? ''));
            });
          }
          const sliced = sorted.slice(0, limit);
          const label = sortCol
            ? `${isAsc ? 'Lowest' : 'Top'} ${sliced.length} by ${sortCol}`
            : `First ${sliced.length} records`;
          const summaryLines = sliced.map((r: any, idx: number) => {
            const nameCol = cols[0];
            const valPart = sortCol && r[sortCol] !== undefined ? ` — ${r[sortCol]}` : '';
            return `${idx + 1}. ${String(r[nameCol] ?? '').trim()}${valPart}`;
          });
          rankedSummaryText = `${label}:\n${summaryLines.join('\n')}`;
          activeExt = { ...prevExt, rows_json: sliced, deduped_row_count: sliced.length };
          setActiveTask(prevTask);
          setReview({
            ...prevReview,
            extractions: [activeExt],
          });
          setShowExtractionTable(true);
        }

        if ((decision.action === 'rank_table' || (isLocalRank && decision.action === 'browser_task')) && rankedSummaryText) {
          setMessages((prev) => [
            ...prev,
            {
              id: `top-a-${Date.now()}`,
              conversation_id: activeConvId || 'followup',
              role: 'assistant',
              content: rankedSummaryText,
              task_id: null,
              task: null,
              created_at: new Date().toISOString(),
            },
          ]);
          return;
        }

        if (decision.action === 'send_telegram') {
          const chatOverride = decision.recipient_value?.trim() || undefined;
          const wantsReport = Boolean(activeExt?.rows_json?.length || sourceTask);
          if (wantsReport) {
            const targetReport =
              activeExt && activeExt.rows_json?.length > 0
                ? await api.createReport({
                    name: rankedSummaryText
                      ? rankedSummaryText.split('\n')[0].replace(/:$/, '')
                      : sourceTask?.instruction?.slice(0, 60) || 'Z-CRM Report',
                    file_format: 'xlsx',
                    rows: activeExt.rows_json,
                    columns: activeExt.columns_json,
                    task_id: prevTask?.id || sourceTask?.id || undefined,
                    source_url: activeExt.source_url || undefined,
                    evidence_refs: activeExt.id ? [activeExt.id] : [],
                  })
                : await resolveConversationReport(sourceTask, api);
            const cleanBody = decision.body && !decision.body.includes('...') ? decision.body.trim() : '';
            const caption = rankedSummaryText
              ? `${cleanBody ? cleanBody + '\n\n' : ''}${rankedSummaryText}`
              : cleanBody || `Report: ${targetReport.name}`;
            const res = await api.sendTelegramReport({
              report_id: targetReport.id,
              caption,
              chat_id: chatOverride,
            });
            setMessages((prev) => [
              ...prev,
              {
                id: `tg-a-${Date.now()}`,
                conversation_id: activeConvId || 'telegram',
                role: 'assistant',
                content: `Sent "${res.report_name || targetReport.name}" (${activeExt?.rows_json?.length ?? targetReport.record_count} rows) to Telegram (chat ${res.chat_id}).`,
                task_id: null,
                task: null,
                created_at: new Date().toISOString(),
              },
            ]);
            toast.push('Sent to Telegram', 'success', res.report_name || targetReport.name);
            return;
          }
          const textToSend = decision.body?.trim() || lastAssistant?.content?.trim() || rawText;
          const res = await api.sendTelegramMessage({ text: textToSend, chat_id: chatOverride });
          setMessages((prev) => [
            ...prev,
            {
              id: `tg-a-${Date.now()}`,
              conversation_id: activeConvId || 'telegram',
              role: 'assistant',
              content: `Sent message to Telegram (chat ${res.chat_id}).`,
              task_id: null,
              task: null,
              created_at: new Date().toISOString(),
            },
          ]);
          toast.push('Sent to Telegram', 'success', `Chat ${res.chat_id}`);
          return;
        }

        if (decision.action === 'send_email' || decision.action === 'send_whatsapp') {
          const isWhatsapp = decision.action === 'send_whatsapp';
          const recipient = decision.recipient_value?.trim();
          if (!recipient) {
            throw new Error(
              `Could not determine which ${isWhatsapp ? 'WhatsApp number' : 'email'} to send to. Check Team Contacts or include their name/email.`,
            );
          }
          const targetReport =
            activeExt && activeExt.rows_json?.length > 0
              ? await api.createReport({
                  name: rankedSummaryText
                    ? rankedSummaryText.split('\n')[0].replace(/:$/, '')
                    : sourceTask?.instruction?.slice(0, 60) || 'Z-CRM Report',
                  file_format: 'xlsx',
                  rows: activeExt.rows_json,
                  columns: activeExt.columns_json,
                  task_id: prevTask?.id || sourceTask?.id || undefined,
                  source_url: activeExt.source_url || undefined,
                  evidence_refs: activeExt.id ? [activeExt.id] : [],
                })
              : sourceTask
                ? await resolveConversationReport(sourceTask, api)
                : (await api.listReports())[0];
          if (!targetReport) {
            throw new Error('No generated report found yet. Run a report or extraction query first.');
          }
          const emailSubject = decision.subject?.trim() || targetReport.name || 'Z-Operator Report';
          const cleanBody = decision.body && !decision.body.includes('...') ? decision.body.trim() : '';
          const emailBody = rankedSummaryText
            ? `${cleanBody || 'Please find attached the requested records.'}\n\n${rankedSummaryText}`
            : cleanBody || 'Attached is the latest verified report from Z-Operator.';
          await api.previewDelivery({
            report_id: targetReport.id,
            task_id: targetReport.task_id || sourceTask?.id || undefined,
            channel: isWhatsapp ? 'whatsapp' : 'email',
            recipients: [recipient],
            subject: emailSubject,
            message_template: emailBody,
          });
          const label = decision.recipient_name ? `${decision.recipient_name} (${recipient})` : recipient;
          setMessages((prev) => [
            ...prev,
            {
              id: `mail-a-${Date.now()}`,
              conversation_id: activeConvId || 'delivery',
              role: 'assistant',
              content: `Queued ${isWhatsapp ? 'WhatsApp' : 'email'} to ${label} (${activeExt?.rows_json?.length ?? targetReport.record_count} rows) with subject "${emailSubject}". Open Approval Inbox to Approve & Send.`,
              task_id: null,
              task: null,
              created_at: new Date().toISOString(),
            },
          ]);
          toast.push('Queued for approval', 'success', label);
          onApprovalsChanged();
          return;
        }
      }

      if (selectedWorkflowId && !overrideInstruction) {
        const prepared = await api.executeWorkflow(selectedWorkflowId, workflowParams, false, true);
        setActiveTask(prepared);
        const result = cancelRequestedRef.current ? await api.cancelTask(prepared.id) : await api.executeTask(prepared.id);
        setActiveTask(result);
        const rev = await api.reviewTask(result.id);
        const wfName = workflows.find((w) => w.id === selectedWorkflowId)?.name || 'Workflow';
        let wfRev = rev;
        const wfExt = rev?.extractions?.[0];
        if (wfExt && wfExt.rows_json?.length > 0 && /\b(daily|today|yesterday|last\s+7\s+days|this\s+week)\b/i.test(`${wfName} ${rawText}`)) {
          const cols = wfExt.columns_json || Object.keys(wfExt.rows_json[0]);
          const dateCol = cols.find((c) => /\b(created|added|date)\b/i.test(c) && !/contacted/i.test(c));
          if (dateCol) {
            const now = new Date();
            const wantsYesterday = /\byesterday\b/i.test(`${wfName} ${rawText}`);
            const wants7 = /\b(last\s+7\s+days|this\s+week)\b/i.test(`${wfName} ${rawText}`);
            const targetDate = new Date(now);
            if (wantsYesterday) targetDate.setDate(now.getDate() - 1);
            const targetFormatted = targetDate
              .toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
              .toLowerCase();
            const targetIso = targetDate.toISOString().slice(0, 10);
            const cutoff7 = new Date(now);
            cutoff7.setDate(now.getDate() - 7);
            const filteredRows = wfExt.rows_json.filter((row: any) => {
              const rawVal = String(row[dateCol] ?? '').trim();
              if (!rawVal || rawVal === '—') return false;
              const lower = rawVal.toLowerCase();
              if (!wants7) {
                if (lower.includes(targetFormatted) || lower.startsWith(targetIso)) return true;
                const parsed = new Date(rawVal);
                return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === targetIso;
              }
              const parsed = new Date(rawVal);
              return !Number.isNaN(parsed.getTime()) && parsed >= cutoff7;
            });
            wfRev = {
              ...rev,
              extractions: [{ ...wfExt, rows_json: filteredRows, deduped_row_count: filteredRows.length }],
            };
          }
        }
        setReview(wfRev);
        setMessages((prev) => [
          ...prev,
          {
            id: `wf-a-${Date.now()}`,
            conversation_id: activeConvId || 'workflow',
            role: 'assistant',
            content: result.status === 'completed' ? `Done — ran "${wfName}".` : `Workflow "${wfName}" finished with status: ${result.status}.`,
            task_id: result.id,
            task: result,
            created_at: new Date().toISOString(),
          },
        ]);
        toast.push('Workflow executed', result.status === 'completed' ? 'success' : 'info');
        onApprovalsChanged();
      } else {
        let convId = activeConvId;
        if (!convId) {
          const created = await api.createConversation(rawText.slice(0, 56) || 'New chat');
          convId = created.id;
          setActiveConvId(convId);
        }

        const turn = await api.sendConversationMessage(convId, {
          content: rawText,
          target_url: effectiveUrl || null,
          execute_immediately: false,
        });

        setActiveTask(turn.task);
        setMessages((prev) => [
          ...prev.filter((m) => m.id !== optimisticUserMsg.id),
          turn.user_message,
          turn.assistant_message,
        ]);
        setConversations((prev) => [
          turn.conversation,
          ...prev.filter((c) => c.id !== turn.conversation.id),
        ]);

        // The task ID is available before execution, so SSE can report progress
        // while this ordinary request performs the work. No background job is created.
        const finished = cancelRequestedRef.current ? await api.cancelTask(turn.task.id) : await api.executeTask(turn.task.id);
        setActiveTask(finished);
        const [rev, detail] = await Promise.all([api.reviewTask(finished.id), api.getConversation(convId)]);
        setReview(rev);
        setMessages(detail.messages);
        if (finished.plan_json?.savings?.skill_name) {
          toast.push(
            `Instant Skill: ${finished.plan_json.savings.skill_name}`,
            'success',
            finished.plan_json.savings.label,
          );
        }
        loadCompileSuggestions();
        onApprovalsChanged();
      }
    } catch (err: any) {
      setMessages((prev) => prev.filter((m) => m.id !== optimisticUserMsg.id));
      toast.push('Execution failed', 'error', err?.message);
    } finally {
      executionRequestRef.current = false;
      setSubmitting(false);
    }
  };

  const handleApproveInline = async (approvalId: string, actionHash: string) => {
    setApprovalBusyId(approvalId);
    try {
      await api.approveAction(approvalId, { expected_action_hash: actionHash, note: 'Approved from workspace' }, true);
      toast.push('Action approved and resumed', 'success');
      if (activeTask) await refreshReview(activeTask.id);
    } catch (err: any) {
      toast.push('Approval failed', 'error', err?.message);
    } finally {
      setApprovalBusyId(null);
    }
  };

  const handleRejectInline = async (approvalId: string, actionHash: string) => {
    setApprovalBusyId(approvalId);
    try {
      await api.rejectAction(approvalId, { expected_action_hash: actionHash, note: 'Rejected from workspace' });
      toast.push('Action rejected', 'info');
      if (activeTask) await refreshReview(activeTask.id);
    } catch (err: any) {
      toast.push('Rejection failed', 'error', err?.message);
    } finally {
      setApprovalBusyId(null);
    }
  };

  const handleCancel = async () => {
    cancelRequestedRef.current = true;
    if (!activeTask) {
      setSubmitting(false);
      toast.push('Stopped', 'info');
      return;
    }
    try {
      await api.cancelTask(activeTask.id);
      setSubmitting(false);
      toast.push('Task stopped', 'info');
      await refreshReview(activeTask.id);
    } catch (err: any) {
      toast.push('Cancel failed', 'error', err?.message);
    }
  };

  const isTaskActive =
    submitting ||
    Boolean(activeTask && ['pending', 'planning', 'running'].includes(activeTask.status));

  const selectedWorkflow = workflows.find((w) => w.id === selectedWorkflowId) || null;
  const latestExtraction = review?.extractions?.[0] || null;
  const pendingApprovals = review?.approvals?.filter((a) => a.status === 'pending') || [];
  const activeConversation = conversations.find((c) => c.id === activeConvId) || null;
  const topCompileSuggestion =
    compileSuggestions.find((s) => !dismissedFps.includes(s.prompt_fingerprint)) || null;

  return (
    <div ref={containerRef} className="flex-1 min-h-0 flex gap-2.5 overflow-hidden relative">
      {/* Centre: Persistent Multi-turn Conversation Workspace */}
      {!studioExpanded && (
        <section className="flex-1 min-w-0 min-h-0 flex flex-col glass-panel rounded-2xl overflow-hidden relative">
          {/* Header bar */}
          <div className="h-12 px-4 border-b border-[var(--border-hairline)] flex items-center justify-between gap-3 shrink-0 relative">
            <div className="flex items-center gap-2 min-w-0">
              <Sparkles className="h-4 w-4 text-[var(--accent)] shrink-0" strokeWidth={1.7} />
              <h1 className="text-[14px] font-semibold tracking-[-0.015em] truncate">
                {activeConversation ? activeConversation.title : 'Ask Z-Operator'}
              </h1>
            </div>
            <div className="flex items-center gap-1 shrink-0">
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8"
                onClick={handleNewChat}
                title="New chat"
                aria-label="New chat"
              >
                <MessageSquarePlus className="h-4 w-4" strokeWidth={1.65} />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                className={`h-8 w-8 ${showHistoryMenu ? 'bg-[var(--accent-soft)] text-[var(--accent)]' : ''}`}
                onClick={() => {
                  setShowHistoryMenu((v) => !v);
                  if (!showHistoryMenu) loadConversations(false);
                }}
                title="Conversation history"
                aria-label="Conversation history"
              >
                <History className="h-4 w-4" strokeWidth={1.65} />
              </Button>
              {!studioOpen && (
                <Button variant="secondary" size="sm" onClick={() => setStudioOpen(true)}>
                  <PanelRightOpen className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Browser Studio</span>
                </Button>
              )}
            </div>

            {/* Conversation History Popover */}
            <LoadingBar active={isTaskActive || submitting} className="absolute left-0 right-0 bottom-0" />
            <AnimatePresence>
              {showHistoryMenu && (
                <motion.div
                  initial={{ opacity: 0, y: -4, scale: 0.98 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: -4, scale: 0.98 }}
                  transition={{ duration: 0.16, ease: [0.23, 1, 0.32, 1] }}
                  className="glass-popover absolute right-3 top-12 w-72 max-h-80 rounded-2xl p-2 z-30 flex flex-col"
                >
                  <div className="flex items-center justify-between px-2 py-1.5 border-b border-[var(--border-hairline)] mb-1">
                    <span className="label-eyebrow">Conversations</span>
                    <button
                      onClick={handleNewChat}
                      className="text-[11px] font-medium text-[var(--accent)] hover:underline cursor-pointer"
                    >
                      + New
                    </button>
                  </div>
                  <div className="overflow-y-auto space-y-0.5 flex-1">
                    {historyLoading && conversations.length === 0 ? (
                      <SkeletonRows count={3} />
                    ) : conversations.length === 0 ? (
                      <p className="text-[12px] text-[var(--text-muted)] text-center py-6">
                        No saved conversations yet.
                      </p>
                    ) : (
                      conversations.map((conv) => (
                        <button
                          key={conv.id}
                          onClick={() => openConversation(conv.id)}
                          className={`group w-full px-2.5 py-2 rounded-xl text-left flex items-center justify-between gap-2 cursor-pointer ${
                            activeConvId === conv.id
                              ? 'bg-[var(--accent-soft)] text-[var(--text-primary)]'
                              : 'hover:bg-[var(--surface-hover)] text-[var(--text-secondary)]'
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <p className="text-[12.5px] font-medium truncate">{conv.title}</p>
                            <p className="text-[10.5px] text-[var(--text-muted)] tabular-nums">
                              {conv.message_count} messages
                            </p>
                          </div>
                          <span
                            role="button"
                            tabIndex={0}
                            onClick={(e) => handleDeleteConversation(conv.id, e)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') handleDeleteConversation(conv.id, e as any);
                            }}
                            className="opacity-0 group-hover:opacity-100 p-1 rounded-lg hover:text-[var(--status-danger)]"
                            aria-label="Delete conversation"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </span>
                        </button>
                      ))
                    )}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          {/* Scrollable multi-turn conversation stream */}
          <div className="flex-1 min-h-0 overflow-y-auto px-4 md:px-6 pt-5 pb-44 space-y-5">
            {messages.length === 0 && !submitting ? (
              <div className="max-w-xl mx-auto pt-12 pb-6 flex flex-col items-center text-center">
                <div className="h-12 w-12 rounded-2xl bg-[var(--text-primary)] text-[var(--text-inverted)] flex items-center justify-center font-semibold text-lg shadow-[var(--shadow-glass)] mb-5">
                  Z
                </div>
                <h2 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--text-primary)]">
                  What would you like automated?
                </h2>
                <p className="text-[13px] text-[var(--text-secondary)] mt-2 max-w-md leading-relaxed">
                  Conversations are saved with persistent memory so you can follow up naturally across turns.
                </p>

                <div className="w-full mt-7 grid gap-2 text-left">
                  {SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      onClick={() => handleSubmit(s)}
                      className="pressable hover-lift w-full px-4 py-3 rounded-2xl bg-[var(--surface-solid)] border border-[var(--border-hairline)] hover:border-[var(--border-strong)] text-[13px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] flex items-center justify-between gap-3 cursor-pointer"
                    >
                      <span>{s}</span>
                      <ArrowUp className="h-3.5 w-3.5 rotate-45 text-[var(--text-muted)] shrink-0" />
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="max-w-3xl mx-auto space-y-4">
                {messages.map((msg) =>
                  msg.role === 'user' ? (
                    <div key={msg.id} className="flex justify-end">
                      <button
                        type="button"
                        onClick={() => msg.task_id && refreshReview(msg.task_id)}
                        className="max-w-[85%] text-left rounded-2xl rounded-br-md px-4 py-2.5 bg-[var(--text-primary)] text-[var(--text-inverted)] text-[13.5px] leading-relaxed shadow-[var(--shadow-subtle)] cursor-pointer"
                      >
                        {msg.content}
                      </button>
                    </div>
                  ) : (
                    <div key={msg.id} className="flex justify-start">
                      <div className="max-w-[88%] surface-card rounded-2xl rounded-bl-md px-4 py-3 space-y-2.5">
                        <p className="text-[13.5px] text-[var(--text-primary)] leading-relaxed">
                          {msg.content}
                        </p>
                        {msg.task?.plan_json?.savings && (
                          <div className="pt-0.5 flex flex-wrap items-center gap-1.5">
                            <SavingsBadge savings={msg.task.plan_json.savings} compact />
                          </div>
                        )}
                        {msg.task?.status === 'needs_clarification' && /url|crm/i.test(msg.content) && (
                          <div className="flex flex-wrap items-center gap-2 pt-0.5">
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={submitting}
                              onClick={() => {
                                const prevUser = messages
                                  .filter((m) => m.role === 'user')
                                  .slice(-1)[0]?.content || '';
                                setShowUrlField(true);
                                setPrompt(prevUser);

                              }}
                            >
                              <Globe className="h-3.5 w-3.5 text-[var(--accent)]" />
                              Specify website
                            </Button>
                            <span className="text-[11.5px] text-[var(--text-muted)]">
                              or reply below to continue this chat
                            </span>
                          </div>
                        )}
                      </div>
                    </div>
                  ),
                )}

                {submitting && liveEvents.length === 0 && (
                  <div className="pl-2 py-1">
                    <div className="relative pl-5 border-l border-[var(--border-hairline)] space-y-2">
                      <div className="relative flex items-center gap-2.5 text-[12.5px] text-[var(--text-secondary)]">
                        <span className="absolute -left-[25px] h-2.5 w-2.5 rounded-full bg-[var(--accent)] ring-4 ring-[var(--bg-canvas)] animate-pulse" />
                        <span>Planning browser steps…</span>
                      </div>
                    </div>
                  </div>
                )}

                {/* Pending Inline Approval Cards */}
                {pendingApprovals.map((ap) => (
                  <motion.div
                    key={ap.id}
                    initial={{ opacity: 0, y: 6 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="rounded-2xl p-4 border border-[var(--status-warning)]/30 bg-[var(--status-warning-soft)] space-y-3"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex items-start gap-2.5">
                        <ShieldCheck className="h-4 w-4 text-[var(--status-warning)] mt-0.5 shrink-0" />
                        <div>
                          <p className="text-[13px] font-semibold text-[var(--text-primary)]">
                            Approval Required · {ap.action_type.replace(/_/g, ' ')}
                          </p>
                          <p className="text-[12px] text-[var(--text-secondary)] mt-0.5">{ap.reason}</p>
                        </div>
                      </div>
                      <StatusBadge status={ap.risk_level} />
                    </div>
                    <p className="text-[11px] font-mono-code text-[var(--text-muted)] truncate">
                      action_hash: {ap.action_hash}
                    </p>
                    <div className="flex items-center gap-2">
                      <Button variant="primary" size="sm" loading={approvalBusyId === ap.id} onClick={() => handleApproveInline(ap.id, ap.action_hash)}>
                        Approve &amp; Resume
                      </Button>
                      <Button variant="danger" size="sm" disabled={approvalBusyId === ap.id} onClick={() => handleRejectInline(ap.id, ap.action_hash)}>
                        Reject
                      </Button>
                    </div>
                  </motion.div>
                ))}

                {/* Extracted Records & Report Download */}
                {latestExtraction && (() => {
                  const tableExpanded = showExtractionTable && !isTaskActive;
                  return (
                  <div className="surface-card rounded-2xl overflow-hidden">
                    <div
                      className={`px-4 py-3 ${tableExpanded ? 'border-b border-[var(--border-hairline)]' : ''} flex flex-wrap items-center justify-between gap-2`}
                    >
                      <button
                        type="button"
                        onClick={() => setShowExtractionTable((v) => !v)}
                        className="flex items-center gap-2 cursor-pointer text-left"
                        aria-expanded={tableExpanded}
                      >
                        {tableExpanded ? (
                          <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                        )}
                        <Table2 className="h-4 w-4 text-[var(--accent)]" strokeWidth={1.6} />
                        <span className="heading-section text-[13px]">Extracted Records</span>
                        <span className="text-[11px] px-2 py-0.5 rounded-full bg-[var(--status-success-soft)] text-[var(--status-success)] font-medium tabular-nums">
                          {latestExtraction.deduped_row_count} verified
                        </span>
                        {latestExtraction.metadata_json?.proof_receipt?.receipt_id && (
                          <span
                            title={`Proof Receipt ${latestExtraction.metadata_json.proof_receipt.receipt_id}\nSHA-256: ${latestExtraction.metadata_json.proof_receipt.sha256}\nSource: ${latestExtraction.metadata_json.proof_receipt.source} (${latestExtraction.metadata_json.proof_receipt.execution_mode})\nRows: ${latestExtraction.metadata_json.proof_receipt.rows_returned} returned / ${latestExtraction.metadata_json.proof_receipt.rows_scanned} scanned\nFilters: ${(latestExtraction.metadata_json.proof_receipt.filters_applied || []).join('; ') || 'None'}`}
                            className="hidden sm:inline-flex items-center gap-1 text-[10.5px] font-mono-code px-2 py-0.5 rounded-full bg-[var(--accent-soft)] text-[var(--accent)] border border-[var(--border-hairline)]"
                          >
                            <ShieldCheck className="h-3 w-3" />
                            {latestExtraction.metadata_json.proof_receipt.receipt_id}
                          </span>
                        )}
                      </button>
                      <div className="flex items-center gap-1.5">
                        {activeTask && (
                          <Button
                            variant="primary"
                            size="sm"
                            loading={downloadingExcel}
                            onClick={async () => {
                              setDownloadingExcel(true);
                              try {
                                if (latestExtraction?.rows_json?.length) {
                                  const rep = await api.createReport({
                                    name: `Report ${activeTask.id.slice(0, 8)}`,
                                    file_format: 'xlsx',
                                    rows: latestExtraction.rows_json,
                                    columns: latestExtraction.columns_json,
                                    task_id: activeTask.id,
                                    source_url: latestExtraction.source_url || undefined,
                                    evidence_refs: latestExtraction.id ? [latestExtraction.id] : [],
                                  });
                                  await downloadAuthenticatedBlob(
                                    rep.download_url,
                                    `${rep.name.replace(/\s+/g, '_')}.xlsx`,
                                  );
                                  toast.push('Excel downloaded', 'success', `${rep.record_count} rows exported.`);
                                } else if (activeTask.excel_download_url) {
                                  await downloadAuthenticatedBlob(
                                    activeTask.excel_download_url,
                                    `z_operator_${activeTask.id.slice(0, 8)}.xlsx`,
                                  );
                                }
                              } catch (e: any) {
                                toast.push('Download failed', 'error', e?.message || 'Could not export Excel.');
                              } finally {
                                setDownloadingExcel(false);
                              }
                            }}
                          >
                            {!downloadingExcel && <Download className="h-3.5 w-3.5" />}
                            {downloadingExcel ? 'Exporting…' : 'Download Excel'}
                          </Button>
                        )}
                        <Button variant="secondary" size="sm" onClick={onNavigateToReports}>
                          Open Reports
                        </Button>
                      </div>
                    </div>
                    {tableExpanded && (
                    <div className="overflow-x-auto">
                      <table className="w-full text-left border-collapse text-[12px]">
                        <thead>
                          <tr className="border-b border-[var(--border-hairline)] bg-[var(--surface-subtle)]/60">
                            {latestExtraction.columns_json.map((col) => (
                              <th key={col} className="px-2.5 py-2 font-medium text-[var(--text-secondary)] whitespace-nowrap">
                                {col}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-hairline)]">
                          {latestExtraction.rows_json.slice(0, 10).map((row, idx) => (
                            <tr key={idx} className="hover:bg-[var(--surface-hover)]/50">
                              {latestExtraction.columns_json.map((col) => (
                                <td key={col} className="px-2.5 py-2 text-[var(--text-primary)] whitespace-nowrap">
                                  {String(row[col] ?? '')}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    )}
                  </div>
                  );
                })()}

                {/* Quiet inline summary + collapsible Details */}
                {activeTask && activeTask.status !== 'needs_clarification' && (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                      <div className="flex items-center gap-2 text-[12px] text-[var(--text-muted)]">
                        {activeTask.verification_json?.verified ? (
                          <span className="inline-flex items-center gap-1 text-[var(--status-success)] font-medium">
                            <CheckCircle2 className="h-3.5 w-3.5" /> Verified
                          </span>
                        ) : activeTask.status === 'failed' ? (
                          <span className="inline-flex items-center gap-1 text-[var(--status-danger)] font-medium">
                            <XCircle className="h-3.5 w-3.5" /> Needs attention
                          </span>
                        ) : (
                          <span className="capitalize font-medium text-[var(--text-secondary)]">
                            {activeTask.status.replace(/_/g, ' ')}
                          </span>
                        )}
                        {review && review.actions.length > 0 && (
                          <>
                            <span>·</span>
                            <span className="tabular-nums">
                              {review.actions.length} step{review.actions.length === 1 ? '' : 's'}
                            </span>
                          </>
                        )}
                        {activeTask.plan_json?.savings && (
                          <SavingsBadge savings={activeTask.plan_json.savings} />
                        )}
                      </div>
                      {activeTask.status === 'completed' && activeTask.verification_json?.verified && <div className="flex gap-2 items-center">
                        <input aria-label="Workflow name" placeholder="Workflow name" className="glass-input rounded-lg px-2 py-1 text-sm" value={workflowName} onChange={e => setWorkflowName(e.target.value)} />
                        <Button size="sm" loading={savingWorkflow} disabled={workflowName.trim().length < 2 || savedTaskIds.includes(activeTask.id)} onClick={async () => {
                          setSavingWorkflow(true);
                          try { await api.promoteTaskToWorkflow(activeTask.id, workflowName.trim(), '', true); setSavedTaskIds(ids => [...ids, activeTask.id]); onApprovalsChanged(); toast.push('Workflow saved', 'success'); }
                          catch (e: any) { toast.push('Save failed', 'error', e.message); }
                          finally { setSavingWorkflow(false); }
                        }}>{savedTaskIds.includes(activeTask.id) ? 'Saved' : 'Save Workflow'}</Button>
                      </div>}
                      <button
                        type="button"
                        onClick={() => setShowTechDetails((v) => !v)}
                        className="text-[11.5px] font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)] inline-flex items-center gap-1 cursor-pointer"
                      >
                        {showTechDetails ? 'Hide details' : 'Details'}
                        <ChevronDown
                          className={`h-3.5 w-3.5 transition-transform ${showTechDetails ? 'rotate-180' : ''}`}
                        />
                      </button>
                    </div>

                    <AnimatePresence>
                      {showTechDetails && (
                        <motion.div
                          initial={{ opacity: 0, height: 0 }}
                          animate={{ opacity: 1, height: 'auto' }}
                          exit={{ opacity: 0, height: 0 }}
                          className="overflow-hidden space-y-2.5 pt-1"
                        >
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                            <div className="surface-card rounded-xl px-3 py-2">
                              <p className="label-eyebrow mb-1">Planner</p>
                              <p className="text-[12.5px] font-medium">
                                {activeTask.plan_json?.planner_source === 'llm'
                                  ? 'LLM'
                                  : activeTask.plan_json?.planner_source
                                    ? activeTask.plan_json.planner_source.charAt(0).toUpperCase() +
                                      activeTask.plan_json.planner_source.slice(1)
                                    : '—'}
                              </p>
                            </div>
                            <div className="surface-card rounded-xl px-3 py-2">
                              <p className="label-eyebrow mb-1">LLM Calls</p>
                              <p className="text-[12.5px] font-semibold tabular-nums flex items-center gap-1">
                                {activeTask.llm_usage.calls_used} / {activeTask.llm_usage.max_calls}
                                {activeTask.llm_usage.calls_used === 0 && (
                                  <Zap className="h-3 w-3 text-[var(--status-success)]" />
                                )}
                              </p>
                            </div>
                            <div className="surface-card rounded-xl px-3 py-2">
                              <p className="label-eyebrow mb-1">Tokens</p>
                              <p className="text-[12.5px] font-semibold tabular-nums">
                                {activeTask.llm_usage.tokens_used.toLocaleString()}
                              </p>
                            </div>
                            <div className="surface-card rounded-xl px-3 py-2">
                              <p className="label-eyebrow mb-1">Verified</p>
                              <p className="text-[12.5px] font-medium">
                                {activeTask.verification_json?.verified ? 'Yes' : 'No'}
                              </p>
                            </div>
                          </div>

                          {review && review.actions.length > 0 && (
                            <div className="surface-card rounded-2xl overflow-hidden divide-y divide-[var(--border-hairline)]">
                              {review.actions.map((act) => {
                                const isOpen = expandedStep === act.step_index;
                                return (
                                  <div key={act.id}>
                                    <button
                                      onClick={() => setExpandedStep(isOpen ? null : act.step_index)}
                                      className="w-full px-3.5 py-2 flex items-center justify-between gap-2 text-left hover:bg-[var(--surface-hover)] cursor-pointer"
                                    >
                                      <div className="flex items-center gap-2 min-w-0">
                                        {act.status === 'success' ? (
                                          <CheckCircle2 className="h-3.5 w-3.5 text-[var(--status-success)] shrink-0" />
                                        ) : act.status === 'failed' || act.status === 'blocked' ? (
                                          <XCircle className="h-3.5 w-3.5 text-[var(--status-danger)] shrink-0" />
                                        ) : (
                                          <Clock className="h-3.5 w-3.5 text-[var(--status-warning)] shrink-0" />
                                        )}
                                        <span className="text-[12px] font-medium capitalize truncate">
                                          {act.action_type.replace(/_/g, ' ')}
                                        </span>
                                      </div>
                                      <div className="flex items-center gap-1.5 shrink-0">
                                        {act.duration_ms !== null && (
                                          <span className="text-[11px] text-[var(--text-muted)] tabular-nums">
                                            {Math.round(act.duration_ms)} ms
                                          </span>
                                        )}
                                        {isOpen ? (
                                          <ChevronDown className="h-3 w-3 text-[var(--text-muted)]" />
                                        ) : (
                                          <ChevronRight className="h-3 w-3 text-[var(--text-muted)]" />
                                        )}
                                      </div>
                                    </button>
                                    {isOpen && (
                                      <pre className="px-3.5 py-2.5 bg-[var(--surface-subtle)] text-[11px] font-mono-code text-[var(--text-secondary)] overflow-x-auto m-0">
                                        {JSON.stringify(
                                          { target: act.target, result: act.result_json, error: act.error_message },
                                          null,
                                          2,
                                        )}
                                      </pre>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          )}
                        </motion.div>
                      )}
                    </AnimatePresence>
                  </div>
                )}

                {liveEvents.length > 0 && (() => {
                  const last = liveEvents[liveEvents.length - 1];
                  const friendlyMap: Record<string, { label: string; dot: string }> = {
                    task_progress: {
                      label: last.data?.total_steps
                        ? `Working on step ${Math.min((last.data.step_index ?? 0) + 1, last.data.total_steps)} of ${last.data.total_steps}`
                        : ({ understand_task: 'Understanding your request', check_cache: 'Checking a saved plan', plan: 'Planning browser steps', verify: 'Verifying the result' } as Record<string, string>)[last.data?.node] || 'Working on your request',
                      dot: 'bg-[var(--accent)]',
                    },
                    approval_required: { label: 'Waiting for your approval', dot: 'bg-[var(--status-warning)]' },
                    task_paused: { label: 'Waiting for your reply', dot: 'bg-[var(--status-warning)]' },
                    task_completed: { label: 'All set', dot: 'bg-[var(--status-success)]' },
                    task_failed: { label: 'Needs attention', dot: 'bg-[var(--status-danger)]' },
                    task_cancelled: { label: 'Stopped', dot: 'bg-[var(--text-muted)]' },
                  };
                  const info = friendlyMap[last.event];
                  if (!info) return null;

                  // Build per-step live status rows from SSE task_progress events
                  const stepMap = new Map<number, { index: number; label: string; status: 'done' | 'running' | 'failed' }>();
                  for (const ev of liveEvents) {
                    if (ev.event === 'task_progress' && typeof ev.data?.step_index === 'number') {
                      const idx = ev.data.step_index;
                      for (const [previous, step] of stepMap) {
                        if (previous < idx && step.status === 'running') step.status = 'done';
                      }
                      if (!ev.data.total_steps || idx >= ev.data.total_steps) continue;
                      const rawLabel =
                        ev.data?.description ||
                        (ev.data?.action_type ? String(ev.data.action_type).replace(/_/g, ' ') : `Step ${idx + 1}`);
                      const rawStatus = String(ev.data?.status || '').toLowerCase();
                      const mapped: 'done' | 'running' | 'failed' =
                        rawStatus === 'failed' || rawStatus === 'error'
                          ? 'failed'
                          : rawStatus === 'succeeded' || rawStatus === 'completed' || rawStatus === 'done'
                            ? 'done'
                            : 'running';
                      stepMap.set(idx, { index: idx, label: rawLabel, status: mapped });
                    }
                  }
                  // Sort so screenshot step always appears last in the timeline
                  const liveSteps = Array.from(stepMap.values()).sort((a, b) => {
                    const aShot = /screenshot/i.test(a.label) ? 1 : 0;
                    const bShot = /screenshot/i.test(b.label) ? 1 : 0;
                    if (aShot !== bShot) return aShot - bShot;
                    return a.index - b.index;
                  });
                  if (last.event === 'task_completed') {
                    for (const s of liveSteps) {
                      if (s.status === 'running') s.status = 'done';
                    }
                  }
                  if (last.event === 'task_failed' && liveSteps.length > 0) {
                    const lastStep = liveSteps[liveSteps.length - 1];
                    if (lastStep.status === 'running') lastStep.status = 'failed';
                  }

                  return (
                    <div className="space-y-2">
                      <div role="status" aria-live="polite" className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[var(--surface-subtle)] border border-[var(--border-hairline)] text-[11.5px] font-medium text-[var(--text-secondary)]">
                        <span className={`h-1.5 w-1.5 rounded-full ${info.dot}`} />
                        {info.label}
                      </div>
                      {liveSteps.length > 0 && isTaskActive && (
                        <div className="pl-2 py-1">
                          <div className="relative pl-5 border-l border-[var(--border-hairline)] space-y-3 max-w-md">
                            {liveSteps.map((s) => (
                              <div
                                key={s.index}
                                className="relative flex items-center gap-2.5 text-[12.5px]"
                              >
                                <span
                                  className={`absolute -left-[25px] h-2.5 w-2.5 rounded-full ring-4 ring-[var(--bg-canvas)] ${
                                    s.status === 'done'
                                      ? 'bg-[var(--status-success)]'
                                      : s.status === 'failed'
                                        ? 'bg-[var(--status-danger)]'
                                        : 'bg-[var(--accent)] animate-pulse'
                                  }`}
                                />
                                <span
                                  className={
                                    s.status === 'done'
                                      ? 'text-[var(--text-secondary)]'
                                      : s.status === 'failed'
                                        ? 'text-[var(--status-danger)] font-medium'
                                        : 'text-[var(--text-primary)] font-medium'
                                  }
                                >
                                  {s.label}
                                </span>
                                {s.status === 'done' && (
                                  <CheckCircle2 className="h-3.5 w-3.5 text-[var(--status-success)] shrink-0 ml-auto" />
                                )}
                                {s.status === 'failed' && (
                                  <XCircle className="h-3.5 w-3.5 text-[var(--status-danger)] shrink-0 ml-auto" />
                                )}
                                {s.status === 'running' && (
                                  <Loader2 className="h-3.5 w-3.5 text-[var(--accent)] animate-spin shrink-0 ml-auto" />
                                )}
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })()}
                <div ref={scrollEndRef} />
              </div>
            )}
          </div>

          {/* Floating Glass Prompt Composer */}
          <div className="absolute bottom-3 left-3 right-3 md:left-6 md:right-6 z-20">
            <div className="max-w-3xl mx-auto">
              {topCompileSuggestion && !isTaskActive && (
                <div className="mb-2 glass-popover rounded-2xl px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 border border-emerald-500/25">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <Zap className="h-3.5 w-3.5 text-emerald-500 shrink-0" />
                      <span className="text-[12px] font-semibold text-[var(--text-primary)] truncate">
                        Repeated {topCompileSuggestion.repeat_count}× · Compile &ldquo;{topCompileSuggestion.suggested_name}&rdquo;
                      </span>
                      <span className="text-[10px] font-medium px-1.5 py-0.5 rounded-full bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border border-emerald-500/25">
                        {topCompileSuggestion.can_upgrade_to_api ? 'Upgrade to Direct API' : 'Zero-AI Replay'}
                      </span>
                    </div>
                    <p className="text-[11px] text-[var(--text-muted)] truncate">
                      {topCompileSuggestion.savings_preview_label}
                    </p>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      variant="primary"
                      size="sm"
                      loading={compilingFp === topCompileSuggestion.prompt_fingerprint}
                      onClick={() => handleCompileSuggestion(topCompileSuggestion)}
                    >
                      {compilingFp !== topCompileSuggestion.prompt_fingerprint && <Zap className="h-3 w-3" />}
                      {compilingFp === topCompileSuggestion.prompt_fingerprint ? 'Compiling…' : 'Compile to Zero-AI'}
                    </Button>
                    <button
                      type="button"
                      onClick={() => handleDismissSuggestion(topCompileSuggestion.prompt_fingerprint)}
                      className="p-1 rounded-lg text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--surface-hover)] cursor-pointer"
                      aria-label="Dismiss skill suggestion"
                      title="Dismiss"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              )}
              {selectedWorkflow && selectedWorkflow.parameters_schema_json.length > 0 && <div className="flex flex-wrap gap-3 px-3 py-2">
                {selectedWorkflow.parameters_schema_json.map(p => <label key={p.name} className="text-xs flex flex-col gap-1">{p.description || p.name}
                  <input className="glass-input rounded-lg px-2 py-1" value={String(workflowParams[p.name] ?? '')} onChange={e => setWorkflowParams({ ...workflowParams, [p.name]: p.param_type === 'number' ? Number(e.target.value) : p.param_type === 'boolean' ? e.target.value === 'true' : e.target.value })} />
                </label>)}
              </div>}
              {(attachedUpload || selectedWorkflow || showUrlField) && (
                <div className="flex flex-wrap items-center gap-1.5 mb-2 px-1">
                  {selectedWorkflow && (
                    <span className="glass-popover inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium">
                      <WorkflowIcon className="h-3 w-3 text-[var(--accent)]" />
                      {selectedWorkflow.name}
                      <button onClick={() => setSelectedWorkflowId('')} className="cursor-pointer hover:text-[var(--status-danger)]" aria-label="Clear workflow">
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  )}
                  {attachedUpload && (
                    <span className="glass-popover inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium">
                      <Paperclip className="h-3 w-3 text-[var(--accent)]" />
                      {attachedUpload.safe_filename} ({attachedUpload.valid_count} rows)
                      <button onClick={() => setAttachedUpload(null)} className="cursor-pointer hover:text-[var(--status-danger)]" aria-label="Remove attachment">
                        <X className="h-3 w-3" />
                      </button>
                    </span>
                  )}
                  {showUrlField && (
                    <div className="glass-popover flex items-center gap-1.5 rounded-full px-3 py-1">
                      <Globe className="h-3 w-3 text-[var(--text-muted)]" />
                      <input
                        value={targetUrl}
                        onChange={(e) => setTargetUrl(e.target.value)}
                        placeholder="Website URL (optional)"
                        className="cmd-input bg-transparent text-[11px] w-56 focus:outline-none text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                      />
                    </div>
                  )}
                </div>
              )}

              <div className="glass-popover rounded-2xl p-2 flex flex-col gap-1.5">
                <textarea
                  rows={2}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      if (!isTaskActive) {
                        handleSubmit();
                      }
                    }
                  }}
                  placeholder={
                    voice.transcribing
                      ? 'Transcribing speech...'
                      : voice.listening
                        ? 'Listening... tap mic to stop'
                      : selectedWorkflow
                        ? `Run saved workflow "${selectedWorkflow.name}" (0 LLM calls)...`
                        : activeConversation
                          ? 'Continue this conversation...'
                          : 'Ask Z-Operator to browse, filter, extract, or generate a report...'
                  }
                  className="cmd-input w-full px-2.5 pt-1.5 pb-1 bg-transparent text-[13.5px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none resize-none leading-relaxed"
                />
                <div className="flex items-center justify-between gap-2 px-1">
                  <div className="flex items-center gap-1 relative">
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept=".xlsx,.csv"
                      onChange={handleAttachFile}
                      className="hidden"
                    />
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8"
                      onClick={() => fileInputRef.current?.click()}
                      disabled={uploading}
                      aria-label="Attach spreadsheet"
                      title="Attach Excel/CSV"
                    >
                      {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Paperclip className="h-4 w-4" />}
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      className={`h-8 w-8 ${showUrlField ? 'text-[var(--accent)] bg-[var(--accent-soft)]' : ''}`}
                      onClick={() => setShowUrlField((v) => !v)}
                      aria-label="Set target URL"
                      title="Target URL"
                    >
                      <Globe className="h-4 w-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setShowWfMenu((v) => !v)}
                      className="h-8 px-2 text-[12px]"
                    >
                      <WorkflowIcon className="h-3.5 w-3.5" />
                      <span className="hidden sm:inline">Workflow</span>
                    </Button>
                    {showWfMenu && (
                      <div className="glass-popover absolute bottom-10 left-0 w-72 rounded-xl p-1.5 z-30">
                        <p className="label-eyebrow px-2 py-1.5">Saved Workflows (Zero-AI)</p>
                        {workflows.length === 0 ? (
                          <p className="text-[12px] text-[var(--text-muted)] px-2 py-2">No saved workflows yet.</p>
                        ) : (
                          workflows.map((wf) => (
                            <button
                              key={wf.id}
                              onClick={() => {
                                setSelectedWorkflowId(wf.id);
                                setShowWfMenu(false);
                              }}
                              className="w-full text-left px-2.5 py-1.5 rounded-lg text-[12px] hover:bg-[var(--surface-hover)] cursor-pointer flex items-center justify-between gap-2"
                            >
                              <span className="truncate font-medium">{wf.name}</span>
                              <span className="text-[10px] text-[var(--text-muted)]">v{wf.version}</span>
                            </button>
                          ))
                        )}
                        {onNavigateToWorkflows && (
                          <div className="mt-1 pt-1 border-t border-[var(--border-hairline)]">
                            <Button
                              variant="secondary"
                              size="sm"
                              className="w-full justify-center text-[12px]"
                              onClick={() => {
                                setShowWfMenu(false);
                                onNavigateToWorkflows();
                              }}
                            >
                              <WorkflowIcon className="h-3.5 w-3.5" />
                              Manage All Workflows
                            </Button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      variant="ghost"
                      size="icon"
                      className={`relative h-8 w-8 rounded-xl transition-all ${
                        voice.transcribing
                          ? 'bg-[var(--accent-soft)] text-[var(--accent)] ring-2 ring-[var(--accent)]/30'
                          : voice.listening
                            ? 'bg-rose-500/15 text-rose-600 dark:text-rose-400 ring-2 ring-rose-500/40'
                            : ''
                      }`}
                      disabled={isTaskActive || voice.transcribing}
                      onClick={() => {
                        if (!voice.listening) {
                          basePromptRef.current = prompt.trim();
                        }
                        voice.toggle();
                      }}
                      aria-label={
                        voice.transcribing
                          ? 'Transcribing speech'
                          : voice.listening
                            ? 'Stop voice input'
                            : 'Start voice input'
                      }
                      aria-pressed={voice.listening}
                      title={
                        voice.transcribing
                          ? 'Transcribing...'
                          : voice.listening
                            ? 'Stop listening'
                            : 'Voice input'
                      }
                    >
                      {voice.listening && (
                        <span className="pointer-events-none absolute inset-0 rounded-xl bg-rose-500/25 animate-ping" />
                      )}
                      {voice.transcribing ? (
                        <Loader2 className="h-4 w-4 animate-spin" strokeWidth={2} />
                      ) : voice.listening ? (
                        <span className="relative flex items-center gap-[2px] h-3.5" aria-hidden="true">
                          <span className="w-[2.5px] h-2 rounded-full bg-current animate-pulse" />
                          <span className="w-[2.5px] h-3.5 rounded-full bg-current animate-pulse [animation-delay:150ms]" />
                          <span className="w-[2.5px] h-2.5 rounded-full bg-current animate-pulse [animation-delay:300ms]" />
                        </span>
                      ) : (
                        <Mic className="h-4 w-4" strokeWidth={1.7} />
                      )}
                    </Button>
                    {isTaskActive ? (
                      <button
                        type="button"
                        onClick={handleCancel}
                        aria-label="Stop running task"
                        title="Stop"
                        className="pressable h-8 w-8 rounded-xl bg-[var(--text-primary)] text-[var(--text-inverted)] hover:opacity-90 flex items-center justify-center cursor-pointer shrink-0 shadow-[var(--shadow-subtle)]"
                      >
                        <span className="h-2.5 w-2.5 rounded-[2.5px] bg-[var(--text-inverted)] block" />
                      </button>
                    ) : (
                      <Button
                        variant="primary"
                        size="icon"
                        className="h-8 w-8 rounded-xl"
                        disabled={!prompt.trim() && !selectedWorkflowId}
                        onClick={() => handleSubmit()}
                        aria-label="Run instruction"
                        title="Run"
                      >
                        <ArrowUp className="h-4 w-4" strokeWidth={2} />
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Draggable Split Handle (desktop only) */}
      {studioOpen && !studioExpanded && (
        <div
          onPointerDown={handleResizeStart}
          onPointerMove={handleResizeMove}
          onPointerUp={handleResizeEnd}
          onPointerCancel={handleResizeEnd}
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize Browser Studio panel"
          className="hidden xl:flex w-1.5 items-center justify-center cursor-col-resize group shrink-0"
        >
          <span className="h-10 w-1 rounded-full bg-[var(--border-strong)] group-hover:bg-[var(--accent)] transition-colors" />
        </div>
      )}

      {/* Right: Browser Studio */}
      {studioOpen && (
        <aside
          style={studioExpanded ? undefined : { width: `${studioWidthPct}%` }}
          className={`hidden xl:flex flex-col min-h-0 shrink-0 ${studioExpanded ? 'flex-1' : 'min-w-[300px] max-w-[680px]'}`}
        >
          <BrowserPreviewPane
            task={activeTask}
            screenshots={review?.screenshots || []}
            liveUrl={latestExtraction?.source_url || activeTask?.target_url}
            expanded={studioExpanded}
            onToggleExpand={() => setStudioExpanded((v) => !v)}
            onCollapse={() => {
              setStudioExpanded(false);
              setStudioOpen(false);
            }}
            onRefresh={activeTask ? () => refreshReview(activeTask.id) : undefined}
          />
        </aside>
      )}
    </div>
  );
}
