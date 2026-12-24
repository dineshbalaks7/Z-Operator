import { useCallback, useEffect, useRef, useState } from 'react';
import { getStoredApiKey } from '../lib/api';

interface SpeechRecognitionResultLike {
  length: number;
  isFinal: boolean;
  [index: number]: { transcript: string; confidence?: number };
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  lang: string;
  onresult: ((event: { results: { length: number; [index: number]: SpeechRecognitionResultLike } }) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

function getSpeechRecognitionCtor(): (new () => SpeechRecognitionLike) | null {
  if (typeof window === 'undefined') return null;
  const browser = window as unknown as {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
  };
  return browser.SpeechRecognition || browser.webkitSpeechRecognition || null;
}

export function useVoiceInput({ onTranscript, onError, onComplete, lang }: {
  /** Full finalized text for this session. Tentative speech is exposed separately. */
  onTranscript: (fullSessionText: string, isFinal: boolean) => void;
  onError?: (message: string) => void;
  onComplete?: (finalizedSessionText: string) => void;
  lang?: string;
}) {
  const [listening, setListening] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [useSarvam, setUseSarvam] = useState(false);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const callbacks = useRef({ onTranscript, onError, onComplete });
  callbacks.current = { onTranscript, onError, onComplete };
  const supported = getSpeechRecognitionCtor() !== null || (typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia);

  useEffect(() => {
    const key = getStoredApiKey();
    if (!key) return;
    fetch('/api/v1/voice/status', { headers: { 'X-API-Key': key } })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data?.sarvam_configured) setUseSarvam(true);
      })
      .catch(() => {});
  }, []);

  const stop = useCallback(() => {
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      recorderRef.current.stop();
      return;
    }
    try {
      recognitionRef.current?.stop();
    } catch {
      callbacks.current.onError?.('Could not finish dictation. Wait for the microphone to stop.');
    }
  }, []);

  const startSarvam = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : 'audio/webm';
      const recorder = new MediaRecorder(stream, { mimeType });
      recorderRef.current = recorder;

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = async () => {
        setListening(false);
        setTranscribing(true);
        setInterimTranscript('Transcribing…');
        recorderRef.current = null;
        streamRef.current?.getTracks().forEach((t) => t.stop());
        streamRef.current = null;
        const blob = new Blob(chunksRef.current, { type: mimeType });
        chunksRef.current = [];
        try {
          const fd = new FormData();
          fd.append('file', blob, 'recording.webm');
          fd.append('language_code', lang || 'unknown');
          const key = getStoredApiKey() || '';
          const resp = await fetch('/api/v1/voice/transcribe', {
            method: 'POST',
            headers: key ? { 'X-API-Key': key } : {},
            body: fd,
          });
          if (!resp.ok) {
            const err = await resp.json().catch(() => ({}));
            throw new Error(err.detail || `Transcription failed (${resp.status})`);
          }
          const data = await resp.json();
          const text = String(data.transcript || '').trim();
          if (text) {
            callbacks.current.onTranscript(text, true);
            callbacks.current.onComplete?.(text);
          } else {
            callbacks.current.onError?.('No speech detected. Try speaking clearly.');
          }
        } catch (err: any) {
          callbacks.current.onError?.(err?.message || 'Sarvam transcription failed.');
        } finally {
          setTranscribing(false);
          setInterimTranscript('');
        }
      };

      recorder.start();
      setListening(true);
      setInterimTranscript('Listening (Sarvam AI)…');
    } catch {
      setListening(false);
      setInterimTranscript('');
      callbacks.current.onError?.('Microphone permission was denied. Allow mic access in your browser.');
    }
  }, [lang]);

  const startBrowser = useCallback(() => {
    if (recognitionRef.current) return;
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      callbacks.current.onError?.('Voice input is not supported in this browser. Try Chrome or Edge.');
      return;
    }
    const recognition = new Ctor();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognition.lang = lang || navigator.language || 'en-US';
    let previousFinal = '';
    let pending = '';
    let hadError = false;
    setInterimTranscript('');

    recognition.onresult = (event) => {
      if (recognitionRef.current !== recognition) return;
      const finalParts: string[] = [];
      const interimParts: string[] = [];
      for (let index = 0; index < event.results.length; index++) {
        const result = event.results[index];
        const text = result[0]?.transcript?.trim();
        if (text) (result.isFinal ? finalParts : interimParts).push(text);
      }
      const finalized = finalParts.join(' ').replace(/\s+/g, ' ').trim();
      pending = interimParts.join(' ').replace(/\s+/g, ' ').trim();
      setInterimTranscript(pending);
      if (finalized !== previousFinal) {
        previousFinal = finalized;
        callbacks.current.onTranscript(finalized, true);
      }
    };
    recognition.onerror = (event) => {
      if (recognitionRef.current !== recognition) return;
      hadError = true;
      const code = event.error || 'unknown';
      const messages: Record<string, string> = {
        'not-allowed': 'Microphone permission was denied. Allow mic access in your browser.',
        'service-not-allowed': 'Speech recognition is unavailable or blocked in this browser.',
        'audio-capture': 'No microphone audio is available. Check your microphone input.',
        'no-speech': 'No speech was detected. Check your microphone and try again.',
        'network': 'The browser speech service could not connect. Check your connection and try again.',
        'language-not-supported': 'This speech language is unavailable. Select another language.',
      };
      if (code !== 'aborted') callbacks.current.onError?.(messages[code] || `Voice input error: ${code}`);
    };
    recognition.onend = () => {
      if (recognitionRef.current !== recognition) return;
      recognitionRef.current = null;
      setListening(false);
      setInterimTranscript('');
      if (pending && !hadError) {
        callbacks.current.onError?.('Some words were not finalized. Please repeat the missing words.');
      } else if (previousFinal && !hadError) {
        callbacks.current.onComplete?.(previousFinal);
      }
    };
    recognitionRef.current = recognition;
    try {
      recognition.start();
      setListening(true);
    } catch {
      recognitionRef.current = null;
      setListening(false);
      callbacks.current.onError?.('Could not start microphone capture.');
    }
  }, [lang]);

  const start = useCallback(() => {
    if (transcribing) return;
    if (useSarvam) void startSarvam();
    else startBrowser();
  }, [transcribing, useSarvam, startSarvam, startBrowser]);

  const toggle = useCallback(() => {
    if (recorderRef.current || recognitionRef.current) stop();
    else start();
  }, [start, stop]);

  useEffect(() => () => {
    streamRef.current?.getTracks().forEach((t) => t.stop());
    const recognition = recognitionRef.current;
    recognitionRef.current = null;
    if (recognition) {
      recognition.onresult = recognition.onerror = recognition.onend = null;
      try { recognition.abort(); } catch { /* already ended */ }
    }
  }, []);

  return { listening, transcribing, interimTranscript, supported, provider: useSarvam ? 'sarvam' : 'browser', start, stop, toggle };
}
