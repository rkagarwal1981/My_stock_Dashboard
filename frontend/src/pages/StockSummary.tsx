import React, { useEffect, useState, useMemo, useCallback, useRef } from 'react';
import axios from 'axios';
import { useAppDispatch } from '../store';
import { addNotifiedTargetId, removeNotifiedTargetId } from '../store/portfolioSlice';
import {
  Box, Typography, Card, CardContent, Grid, Button, Divider,
  CircularProgress, Chip, Table, TableBody, TableCell, TableHead, TableRow,
  Select, MenuItem, FormControl, InputLabel, IconButton, Dialog, DialogTitle,
  DialogContent, DialogActions, TextField, Radio, RadioGroup, FormControlLabel,
  Tooltip, Tabs, Tab, Checkbox
} from '@mui/material';
import TrackChangesIcon from '@mui/icons-material/TrackChanges';
import FlagIcon from '@mui/icons-material/Flag';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import ArrowForwardIosIcon from '@mui/icons-material/ArrowForwardIos';
import ArrowBackIosNewIcon from '@mui/icons-material/ArrowBackIosNew';
import AddIcon from '@mui/icons-material/Add';
import DeleteIcon from '@mui/icons-material/Delete';
import EditIcon from '@mui/icons-material/Edit';
import AttachFileIcon from '@mui/icons-material/AttachFile';
import PictureAsPdfIcon from '@mui/icons-material/PictureAsPdf';
import NoteAltIcon from '@mui/icons-material/NoteAlt';
import VisibilityIcon from '@mui/icons-material/Visibility';
import CloseIcon from '@mui/icons-material/Close';
import CameraAltIcon from '@mui/icons-material/CameraAlt';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import RefreshIcon from '@mui/icons-material/Refresh';
import ScienceIcon from '@mui/icons-material/Science';
import {
  ResponsiveContainer, BarChart, Bar, LineChart, Line, ComposedChart, Legend, XAxis, YAxis, Tooltip as RechartsTooltip, CartesianGrid, LabelList, Cell, ReferenceLine
} from 'recharts';

interface StockSummaryProps {
  scrip: string;
  onBack: () => void;
  scripList?: string[];
  onSelectScrip?: (scrip: string) => void;
  onRefreshData?: () => void;
  onRunBacktest?: (scrip: string) => void;
}

const BOOKMARK_COLORS: { key: string; color: string; label: string }[] = [
  { key: 'red', color: '#ef4444', label: 'Red' },
  { key: 'orange', color: '#f59e0b', label: 'Orange' },
  { key: 'yellow', color: '#eab308', label: 'Yellow' },
  { key: 'green', color: '#10b981', label: 'Green' },
  { key: 'blue', color: '#2962ff', label: 'Blue' },
];

const EMPTY_TARGET_FORM = {
  type: 'Buy',
  target_price: '',
  category: '',
  comment: '',
  bookmark: '',
  triggered: false,
};

const FUND_CODE_TO_OFFICIAL_NAME: Record<string, string> = {
  H: 'HDFC Flexi Cap Fund',
  P: 'Parag Parikh Flexi Cap Fund',
  Q: 'Quant Flexi Cap Fund',
  J: 'JM Flexicap Fund',
  HV: 'HDFC Value Fund',
  HS: 'HSBC Value Fund',
  IC: 'ICICI Value Fund',
};

const StockSummary: React.FC<StockSummaryProps> = ({
  scrip,
  onBack,
  scripList,
  onSelectScrip,
  onRefreshData,
  onRunBacktest
}) => {
  const dispatch = useAppDispatch();
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [chartMode, setChartMode] = useState<'qty' | 'price'>('qty');
  const [chartTab, setChartTab] = useState<0 | 1 | 2>(0); // 0 = Daily Trend, 1 = Transaction Flow & Realized Profitability, 2 = Cumulative Holding Value Trend
  const [cumChartMode, setCumChartMode] = useState<'invested' | 'market' | 'qty'>('invested');
  const [dailyTrendRaw, setDailyTrendRaw] = useState<{ date: string; close: number; dma50: number | null }[]>([]);
  const [dailyTrendLoading, setDailyTrendLoading] = useState<boolean>(false);
  const [dailyTrendRange, setDailyTrendRange] = useState<'3M' | '6M' | '1Y' | 'ALL'>('ALL');

  // Target setting state for this scrip
  const [scripTargets, setScripTargets] = useState<any[]>([]);

  // Target dialog state (shared create/edit)
  const [targetDialogOpen, setTargetDialogOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<any | null>(null); // null = create mode
  const [targetForm, setTargetForm] = useState({ ...EMPTY_TARGET_FORM });

  // Categories for the target form
  const [categories, setCategories] = useState<string[]>([]);
  const [categoryDialogOpen, setCategoryDialogOpen] = useState(false);
  const [newCategoryName, setNewCategoryName] = useState('');

  // ─── Bottom-left panel tab state ────────────────────────────────────────────
  const [bottomTab, setBottomTab] = useState<0 | 1>(0); // 0 = Active Targets, 1 = Attachments & Comments

  // ─── Bottom-right panel tab state (Settlement History vs Mutual Funds) ──────
  const [rightTab, setRightTab] = useState<0 | 1>(0); // 0 = Settlement History, 1 = Mutual Funds
  const [selectedMfCode, setSelectedMfCode] = useState<string>('');

  // ─── Research Notes state ────────────────────────────────────────────────────
  const [noteText, setNoteText] = useState('');
  const [noteSaving, setNoteSaving] = useState(false);
  const noteSaveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // ─── Attachments state ───────────────────────────────────────────────────────
  const [attachments, setAttachments] = useState<{ id: number; filename: string; stored_filename: string; uploaded_at: string }[]>([]);
  const [attachUploading, setAttachUploading] = useState(false);
  const [attachError, setAttachError] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);

  // ─── PDF Viewer modal state ──────────────────────────────────────────────────
  const [pdfViewerOpen, setPdfViewerOpen] = useState(false);
  const [pdfViewerUrl, setPdfViewerUrl] = useState('');
  const [pdfViewerFilename, setPdfViewerFilename] = useState('');

  // ─── Screener.in Snapshot Modal state ────────────────────────────────────────
  const [screenerModalOpen, setScreenerModalOpen] = useState<boolean>(false);
  const [screenerLoading, setScreenerLoading] = useState<boolean>(false);
  const [screenerError, setScreenerError] = useState<string | null>(null);
  const [screenerData, setScreenerData] = useState<{
    symbol: string;
    screener_url: string;
    chart_url: string | null;
    peers_url: string | null;
    captured_at: string | null;
    age_days: number | null;
  } | null>(null);

  const cleanScreenerSymbol = (rawScript: string): string => {
    let sym = String(rawScript || '').split('|')[0].trim().toUpperCase();
    if (sym.endsWith('-EQ')) {
      sym = sym.slice(0, -3).trim();
    }
    return sym;
  };

  const handleOpenScreenerWeb = (rawScript: string, e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    const sym = cleanScreenerSymbol(rawScript);
    if (!sym) return;
    window.open(
      `https://www.screener.in/company/${encodeURIComponent(sym)}/consolidated/`,
      '_blank',
      'noopener,noreferrer'
    );
  };

  const handleOpenScreenerSnapshot = async (
    rawScript: string,
    force: boolean = false,
    e?: React.MouseEvent
  ) => {
    if (e) e.stopPropagation();
    const sym = cleanScreenerSymbol(rawScript);
    if (!sym) return;

    setScreenerModalOpen(true);
    setScreenerLoading(true);
    setScreenerError(null);
    if (!force || !screenerData || screenerData.symbol !== sym) {
      setScreenerData({
        symbol: sym,
        screener_url: `https://www.screener.in/company/${sym}/consolidated/`,
        chart_url: null,
        peers_url: null,
        captured_at: null,
        age_days: null
      });
    }

    try {
      const res = await axios.get(
        `/api/watchlist/screener/${encodeURIComponent(sym)}?force=${force}`
      );
      setScreenerData(res.data);
    } catch (err: any) {
      const detail =
        err?.response?.data?.detail || `Failed to load Screener.in snapshot for ${sym}.`;
      setScreenerError(detail);
    } finally {
      setScreenerLoading(false);
    }
  };

  const renderScreenerActions = (rawScript: string) => {
    const sym = cleanScreenerSymbol(rawScript);
    if (!sym) return null;
    return (
      <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.6 }}>
        <Tooltip title={`View ${sym} Screener Snapshot (PE/EPS Chart & Peers — Cached 90d)`} arrow>
          <IconButton
            size="small"
            onClick={e => handleOpenScreenerSnapshot(sym, false, e)}
            sx={{
              p: 0.5,
              color: '#38bdf8',
              bgcolor: 'rgba(56,189,248,0.1)',
              border: '1px solid rgba(56,189,248,0.25)',
              borderRadius: 1.25,
              '&:hover': { bgcolor: 'rgba(56,189,248,0.22)', color: '#7dd3fc' }
            }}
          >
            <CameraAltIcon sx={{ fontSize: 16 }} />
          </IconButton>
        </Tooltip>
        <Tooltip title={`Open ${sym} on Screener.in in new tab`} arrow>
          <IconButton
            size="small"
            onClick={e => handleOpenScreenerWeb(sym, e)}
            sx={{
              p: 0.5,
              color: '#a78bfa',
              bgcolor: 'rgba(167,139,250,0.1)',
              border: '1px solid rgba(167,139,250,0.25)',
              borderRadius: 1.25,
              '&:hover': { bgcolor: 'rgba(167,139,250,0.22)', color: '#c4b5fd' }
            }}
          >
            <OpenInNewIcon sx={{ fontSize: 16 }} />
          </IconButton>
        </Tooltip>
      </Box>
    );
  };

  const loadStockData = async () => {
    try {
      setLoading(true);
      const res = await axios.get(`/api/stock/${encodeURIComponent(scrip)}`);
      setData(res.data);
    } catch (e: any) {
      setError(e.response?.data?.detail || 'Failed to load stock data.');
    } finally {
      setLoading(false);
    }
  };

  const loadScripTargets = useCallback(async () => {
    try {
      const res = await axios.get('/api/targets');
      const all = res.data || [];
      setScripTargets(all.filter((t: any) => t.script === scrip));
    } catch (e) {
      console.error('Failed to load targets:', e);
    }
  }, [scrip]);

  const loadCategories = useCallback(async () => {
    try {
      const res = await axios.get('/api/target-categories');
      setCategories(res.data);
    } catch (e) {
      console.error('Failed to load categories:', e);
    }
  }, []);

  const loadDailyTrend = useCallback(async () => {
    if (!scrip) return;
    try {
      setDailyTrendLoading(true);
      const res = await axios.get(`/api/stock-summary/${encodeURIComponent(scrip)}/daily-trend`);
      setDailyTrendRaw(res.data?.series || []);
    } catch (e) {
      console.error('Failed to load daily trend:', e);
      setDailyTrendRaw([]);
    } finally {
      setDailyTrendLoading(false);
    }
  }, [scrip]);

  useEffect(() => {
    loadStockData();
    loadDailyTrend();
    loadScripTargets();
    loadCategories();
    loadNote();
    loadAttachments();
  }, [scrip]);

  // Merge user's actual Buy/Sell transactions onto the daily Close + 50-DMA series
  const dailyTrendChartData = useMemo(() => {
    if (!dailyTrendRaw || dailyTrendRaw.length === 0) return [];

    // Apply quick timeframe slice
    let sliced = dailyTrendRaw;
    if (dailyTrendRange !== 'ALL') {
      const daysBack = dailyTrendRange === '3M' ? 92 : dailyTrendRange === '6M' ? 183 : 366;
      const cutoff = new Date();
      cutoff.setDate(cutoff.getDate() - daysBack);
      const cutoffIso = cutoff.toISOString().slice(0, 10);
      sliced = dailyTrendRaw.filter((pt) => pt.date >= cutoffIso);
    }

    const dateIndexMap = new Map<string, number>();
    sliced.forEach((pt, idx) => dateIndexMap.set(pt.date, idx));

    const findNearestIdx = (iso: string): number => {
      const exact = dateIndexMap.get(iso);
      if (exact !== undefined) return exact;
      // Snap special trading days (e.g. weekend/Muhurat) to nearest trading day within ±2 days
      const targetMs = new Date(iso).getTime();
      let bestIdx = -1;
      let bestDiff = Infinity;
      for (let i = 0; i < sliced.length; i++) {
        const diff = Math.abs(new Date(sliced[i].date).getTime() - targetMs);
        if (diff <= 2 * 86400000 && diff < bestDiff) {
          bestDiff = diff;
          bestIdx = i;
        }
      }
      return bestIdx;
    };

    const enriched = sliced.map((pt) => ({
      ...pt,
      buyQty: 0,
      buyVal: 0,
      buyAvgPrice: null as number | null,
      buyBrokers: [] as string[],
      sellQty: 0,
      sellVal: 0,
      sellAvgPrice: null as number | null,
      sellBrokers: [] as string[],
    }));

    const timeline: any[] = data?.timeline ?? [];
    for (const tx of timeline) {
      if (!tx.date) continue;
      const dStr = String(tx.date).slice(0, 10);
      const idx = findNearestIdx(dStr);
      if (idx === -1) continue;
      const pt = enriched[idx];
      const qty = Number(tx.quantity || 0);
      const price = Number(tx.price || 0);
      const val = qty * price;
      const bs = String(tx.buy_sell || '').toUpperCase();
      if (bs === 'BUY' && qty > 0) {
        pt.buyQty += qty;
        pt.buyVal += val;
        if (tx.broker && !pt.buyBrokers.includes(tx.broker)) pt.buyBrokers.push(tx.broker);
      } else if (bs === 'SELL' && qty > 0) {
        pt.sellQty += qty;
        pt.sellVal += val;
        if (tx.broker && !pt.sellBrokers.includes(tx.broker)) pt.sellBrokers.push(tx.broker);
      }
    }

    for (const pt of enriched) {
      if (pt.buyQty > 0) pt.buyAvgPrice = Number((pt.buyVal / pt.buyQty).toFixed(2));
      if (pt.sellQty > 0) pt.sellAvgPrice = Number((pt.sellVal / pt.sellQty).toFixed(2));
    }

    return enriched;
  }, [dailyTrendRaw, dailyTrendRange, data?.timeline]);

  const dailyTrendCounts = useMemo(() => {
    let buys = 0;
    let sells = 0;
    for (const pt of dailyTrendChartData) {
      if (pt.buyQty > 0) buys++;
      if (pt.sellQty > 0) sells++;
    }
    return { buys, sells };
  }, [dailyTrendChartData]);

  const renderDailyTrendDot = (props: any) => {
    const { cx, cy, payload, index } = props;
    if (cx == null || cy == null || !payload) return <g key={`dt-empty-${index}`} />;
    const hasBuy = payload.buyQty > 0;
    const hasSell = payload.sellQty > 0;
    if (!hasBuy && !hasSell) return <g key={`dt-none-${index}`} />;

    if (hasBuy && hasSell) {
      return (
        <g key={`dt-both-${payload.date}`}>
          <circle cx={cx} cy={cy - 6} r={5.5} fill="#10b981" stroke="#ffffff" strokeWidth={1.6} />
          <circle cx={cx} cy={cy + 6} r={5.5} fill="#f43f5e" stroke="#ffffff" strokeWidth={1.6} />
        </g>
      );
    }
    if (hasBuy) {
      return (
        <g key={`dt-buy-${payload.date}`}>
          <circle cx={cx} cy={cy} r={6} fill="#10b981" stroke="#ffffff" strokeWidth={1.8} />
        </g>
      );
    }
    return (
      <g key={`dt-sell-${payload.date}`}>
        <circle cx={cx} cy={cy} r={6} fill="#f43f5e" stroke="#ffffff" strokeWidth={1.8} />
      </g>
    );
  };

  const mfFunds: any[] = data?.mutual_funds?.funds ?? [];
  const mfMonths: string[] = data?.mutual_funds?.months ?? [];

  useEffect(() => {
    if (mfFunds.length > 0) {
      if (!selectedMfCode || !mfFunds.some((f: any) => f.fund_code === selectedMfCode)) {
        setSelectedMfCode(mfFunds[0].fund_code);
      }
    } else {
      setSelectedMfCode('');
    }
  }, [mfFunds, selectedMfCode]);

  const activeMfFund = useMemo(() => {
    if (!mfFunds || mfFunds.length === 0) return null;
    return mfFunds.find((f: any) => f.fund_code === selectedMfCode) || mfFunds[0];
  }, [mfFunds, selectedMfCode]);

  const mfHoldingChartData = useMemo(() => {
    if (!activeMfFund || !mfMonths || mfMonths.length === 0) return [];
    return mfMonths.map((m: string) => ({
      month: m,
      value: Number((activeMfFund.month_values?.[m] ?? 0).toFixed(2)),
    }));
  }, [activeMfFund, mfMonths]);

  const mfChangeChartData = useMemo(() => {
    if (!activeMfFund || !mfMonths || mfMonths.length === 0) return [];
    return mfMonths.map((m: string, idx: number) => {
      const current = activeMfFund.month_values?.[m] ?? 0;
      const prev = idx > 0 ? (activeMfFund.month_values?.[mfMonths[idx - 1]] ?? 0) : 0;
      const diff = idx > 0 ? current - prev : 0;
      let pct: number | null = null;
      if (idx > 0) {
        if (prev > 0) {
          pct = (diff / prev) * 100;
        } else if (current > 0) {
          pct = 100;
        } else {
          pct = 0;
        }
      }
      return {
        month: m,
        change: Number(diff.toFixed(2)),
        pct: pct !== null ? Number(pct.toFixed(1)) : null,
      };
    });
  }, [activeMfFund, mfMonths]);

  // ─── Research Notes helpers ──────────────────────────────────────────────────

  const loadNote = useCallback(async () => {
    try {
      const res = await axios.get(`/api/research/note/${encodeURIComponent(scrip)}`);
      setNoteText(res.data.note_text || '');
    } catch (e) {
      console.error('Failed to load note:', e);
    }
  }, [scrip]);

  const handleNoteChange = (text: string) => {
    setNoteText(text);
    // Debounce auto-save: 1.2 s after last keystroke
    if (noteSaveTimer.current) clearTimeout(noteSaveTimer.current);
    noteSaveTimer.current = setTimeout(async () => {
      try {
        setNoteSaving(true);
        await axios.put(`/api/research/note/${encodeURIComponent(scrip)}`, { note_text: text });
      } catch (e) {
        console.error('Failed to save note:', e);
      } finally {
        setNoteSaving(false);
      }
    }, 1200);
  };

  // ─── Attachment helpers ──────────────────────────────────────────────────────

  const loadAttachments = useCallback(async () => {
    try {
      const res = await axios.get(`/api/research/attachments/${encodeURIComponent(scrip)}`);
      setAttachments(res.data || []);
    } catch (e) {
      console.error('Failed to load attachments:', e);
    }
  }, [scrip]);

  const handleAttachUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.pdf')) {
      setAttachError('Only PDF files are allowed.');
      return;
    }
    if (attachments.length >= 3) {
      setAttachError('Maximum 3 attachments allowed. Please delete one first.');
      return;
    }
    setAttachError('');
    setAttachUploading(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      await axios.post(`/api/research/attachments/${encodeURIComponent(scrip)}`, fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      await loadAttachments();
    } catch (err: any) {
      setAttachError(err.response?.data?.detail || 'Upload failed.');
    } finally {
      setAttachUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleAttachDelete = async (id: number) => {
    try {
      await axios.delete(`/api/research/attachments/${encodeURIComponent(scrip)}/${id}`);
      setAttachments(prev => prev.filter(a => a.id !== id));
    } catch (e) {
      console.error('Failed to delete attachment:', e);
    }
  };

  const handleAttachView = (storedFilename: string, filename: string) => {
    const url = `http://localhost:8000/static/research/${encodeURIComponent(storedFilename)}`;
    setPdfViewerUrl(url);
    setPdfViewerFilename(filename);
    setPdfViewerOpen(true);
  };

  const handleClosePdfViewer = () => {
    setPdfViewerOpen(false);
    setPdfViewerUrl('');
    setPdfViewerFilename('');
  };

  // ─── Target Dialog helpers ──────────────────────────────────────────────────

  const openCreateDialog = () => {
    setEditTarget(null);
    setTargetForm({ ...EMPTY_TARGET_FORM });
    setTargetDialogOpen(true);
  };

  const openEditDialog = (t: any) => {
    setEditTarget(t);
    setTargetForm({
      type: t.type || 'Buy',
      target_price: t.target_price != null ? String(t.target_price) : '',
      category: t.category || '',
      comment: t.comment || '',
      bookmark: t.bookmark || '',
      triggered: Boolean(t.triggered),
    });
    setTargetDialogOpen(true);
  };

  const closeTargetDialog = () => {
    setTargetDialogOpen(false);
    setEditTarget(null);
    setTargetForm({ ...EMPTY_TARGET_FORM });
  };

  const handleAddOrSaveTarget = async () => {
    if (!targetForm.target_price) return;
    try {
      if (editTarget) {
        // Edit mode — PUT (backend will auto-overwrite date)
        await axios.put(`/api/targets/${editTarget.id}`, {
          type: targetForm.type,
          target_price: parseFloat(targetForm.target_price),
          category: targetForm.category || null,
          comment: targetForm.comment || null,
          bookmark: targetForm.bookmark || null,
          triggered: targetForm.triggered ? 1 : 0,
        });
        if (!targetForm.triggered) {
          const newPrice = parseFloat(targetForm.target_price);
          const priceOrTypeChanged =
            Number(editTarget.target_price) !== newPrice || editTarget.type !== targetForm.type;
          if (priceOrTypeChanged) {
            dispatch(removeNotifiedTargetId(editTarget.id));
          } else {
            dispatch(addNotifiedTargetId(editTarget.id));
          }
        }
      } else {
        // Create mode — POST
        await axios.post('/api/targets', {
          script: scrip,
          type: targetForm.type,
          target_price: parseFloat(targetForm.target_price),
          category: targetForm.category || null,
          comment: targetForm.comment || null,
          bookmark: targetForm.bookmark || null,
        });
      }
      closeTargetDialog();
      loadScripTargets();
      if (onRefreshData) onRefreshData();
    } catch (e) {
      console.error('Failed to save target:', e);
    }
  };

  const handleDeleteTarget = async (id: number) => {
    try {
      await axios.delete(`/api/targets/${id}`);
      loadScripTargets();
      if (onRefreshData) onRefreshData();
    } catch (e) {
      console.error('Failed to delete target:', e);
    }
  };

  const handleAddCategory = async () => {
    if (!newCategoryName.trim()) return;
    try {
      await axios.post('/api/target-categories', { name: newCategoryName.trim() });
      setNewCategoryName('');
      setCategoryDialogOpen(false);
      loadCategories();
    } catch (e) {
      console.error('Failed to add category:', e);
    }
  };

  // ─── Formatting ─────────────────────────────────────────────────────────────

  const fmt = (v: number | null) => v != null ? `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 })}` : '—';
  const fmtDate = (v: string) => v ? new Date(v).toLocaleDateString('en-IN') : '—';

  // ─── Navigation ─────────────────────────────────────────────────────────────

  const currentIndex = scripList ? scripList.indexOf(scrip) : -1;

  const handlePrev = () => {
    if (scripList && currentIndex > 0 && onSelectScrip) {
      onSelectScrip(scripList[currentIndex - 1]);
    }
  };

  const handleNext = () => {
    if (scripList && currentIndex < scripList.length - 1 && onSelectScrip) {
      onSelectScrip(scripList[currentIndex + 1]);
    }
  };

  // ─── Chart ──────────────────────────────────────────────────────────────────

  const chartData = useMemo(() => {
    if (!data) return [];

    const dateMap: {
      [dateStr: string]: {
        date: string;
        buyQty: number;
        sellQty: number;
        buyValue?: number;
        sellValue?: number;
        pnl: number;
        holdingDaysSum: number;
        holdingDaysCount: number;
      };
    } = {};

    const getDateStr = (d: any) => {
      if (!d) return '';
      return d.split('T')[0].split(' ')[0];
    };

    (data.timeline ?? []).forEach((t: any) => {
      const dStr = getDateStr(t.date);
      if (!dStr) return;

      if (!dateMap[dStr]) {
        dateMap[dStr] = {
          date: dStr,
          buyQty: 0,
          sellQty: 0,
          buyValue: 0,
          sellValue: 0,
          pnl: 0,
          holdingDaysSum: 0,
          holdingDaysCount: 0
        };
      }

      if (t.buy_sell === 'BUY') {
        dateMap[dStr].buyQty += Number(t.quantity);
        dateMap[dStr].buyValue = (dateMap[dStr].buyValue ?? 0) + (Number(t.quantity) * Number(t.price));
      } else if (t.buy_sell === 'SELL') {
        dateMap[dStr].sellQty += Number(t.quantity);
        dateMap[dStr].sellValue = (dateMap[dStr].sellValue ?? 0) + (Number(t.quantity) * Number(t.price));
      }
    });

    (data.settlement_history ?? []).forEach((sh: any) => {
      const dStr = getDateStr(sh.sell_date);
      if (!dStr) return;

      if (!dateMap[dStr]) {
        dateMap[dStr] = {
          date: dStr,
          buyQty: 0,
          sellQty: 0,
          buyValue: 0,
          sellValue: 0,
          pnl: 0,
          holdingDaysSum: 0,
          holdingDaysCount: 0
        };
      }

      if (sh.pnl != null) {
        dateMap[dStr].pnl += Number(sh.pnl);
      }

      if (sh.holding_days != null) {
        const qty = sh.qty ?? sh.sum_of_qty ?? 1;
        dateMap[dStr].holdingDaysSum += Number(sh.holding_days) * Number(qty);
        dateMap[dStr].holdingDaysCount += Number(qty);
      }
    });

    const sortedAll = Object.values(dateMap)
      .map(item => {
        const buyPrice = item.buyQty > 0 ? (item.buyValue ?? 0) / item.buyQty : 0;
        const sellPrice = item.sellQty > 0 ? (item.sellValue ?? 0) / item.sellQty : 0;
        const totalDayQty = item.buyQty + item.sellQty;
        const totalDayVal = (item.buyValue ?? 0) + (item.sellValue ?? 0);
        const dayAvgPrice = totalDayQty > 0 ? totalDayVal / totalDayQty : 0;
        return {
          ...item,
          buyPrice,
          sellPrice,
          dayAvgPrice,
          holdingDays: item.holdingDaysCount > 0 ? (item.holdingDaysSum / item.holdingDaysCount) : null
        };
      })
      .sort((a, b) => a.date.localeCompare(b.date));

    // Walk full chronological history to compute LIFO open lots and cumulative holding value on each transaction day
    const openLots: { qty: number; price: number }[] = [];
    let lastKnownPrice = 0;

    const withCumulative = sortedAll.map(item => {
      if (item.dayAvgPrice > 0) {
        lastKnownPrice = item.dayAvgPrice;
      }
      if (item.buyQty > 0) {
        openLots.push({ qty: item.buyQty, price: item.buyPrice });
      }
      if (item.sellQty > 0) {
        let remSell = item.sellQty;
        while (remSell > 0 && openLots.length > 0) {
          const top = openLots[openLots.length - 1];
          const matched = Math.min(remSell, top.qty);
          top.qty -= matched;
          remSell -= matched;
          if (top.qty <= 1e-6) {
            openLots.pop();
          }
        }
      }
      const cumQty = Math.round(openLots.reduce((acc, l) => acc + l.qty, 0) * 100) / 100;
      const cumInvestedValue = Math.round(openLots.reduce((acc, l) => acc + l.qty * l.price, 0));
      const refPrice = item.dayAvgPrice > 0 ? item.dayAvgPrice : lastKnownPrice;
      const cumMarketValue = Math.round(cumQty * refPrice);

      return {
        ...item,
        cumQty,
        cumInvestedValue,
        cumMarketValue,
      };
    });

    return withCumulative.slice(-30);
  }, [data]);

  // Dynamic Y-axis domain for price mode.
  // Floor = max(avgPrice / 2,  minPrice − avgPrice × 8%)
  //   • "avgPrice / 2"        → user's proportional zoom anchor (e.g. Reliance ₹1300 → ₹650)
  //   • "minPrice − avg×8%"   → tight band just below the actual lowest traded price
  // Taking the HIGHER of the two prevents the axis from going unnecessarily low
  // while still amplifying small price movements clearly.
  // Ceiling = maxPrice + avg×3% so top labels have room.
  const priceYDomain = useMemo(() => {
    const prices = chartData.flatMap(d => [
      d.buyPrice > 0 ? d.buyPrice : null,
      d.sellPrice > 0 ? d.sellPrice : null,
    ]).filter((p): p is number => p !== null);
    if (prices.length === 0) return ['auto', 'auto'] as [string, string];

    const minP  = Math.min(...prices);
    const maxP  = Math.max(...prices);
    const avgP  = prices.reduce((s, p) => s + p, 0) / prices.length;

    // Two candidate floors — pick the one that results in a higher (tighter) start
    const floorHalfAvg   = avgP / 2;                 // user's idea: half of average price
    const floorTightBand = minP - avgP * 0.08;        // 8% of avg below the lowest price

    const yMin = Math.floor(Math.max(floorHalfAvg, floorTightBand));
    const yMax = Math.ceil(maxP + avgP * 0.03);       // 3% headroom above highest price

    return [yMin, yMax] as [number, number];
  }, [chartData]);

  const calculateRowReturn = (r: any) => {
    const buyPrice = Number(r.price || 0);
    const qty = Number(r.qty ?? r.sum_of_qty ?? 0);
    const pnl = Number(r.pnl ?? 0);
    const buyingAmount = buyPrice * qty;
    if (buyingAmount <= 0) return 0;
    return (pnl / buyingAmount) * 100;
  };

  const totalReturnPct = useMemo(() => {
    if (!data || !data.settlement_history || data.settlement_history.length === 0) return 0;

    let totalBuyingAmount = 0;
    let totalPnl = 0;

    data.settlement_history.forEach((r: any) => {
      const qty = Number(r.qty ?? r.sum_of_qty ?? 0);
      const buyPrice = Number(r.price || 0);
      const pnl = Number(r.pnl ?? 0);
      if (buyPrice <= 0 || qty <= 0) return;

      totalBuyingAmount += buyPrice * qty;
      totalPnl += pnl;
    });

    if (totalBuyingAmount <= 0) return 0;
    return (totalPnl / totalBuyingAmount) * 100;
  }, [data]);

  // ─── Avg Holding Days: straight mean of all settled rows with valid holding_days ──
  const avgHoldingDays = useMemo(() => {
    if (!data?.settlement_history) return null;
    const valid = data.settlement_history.filter(
      (r: any) => r.holding_days != null && !isNaN(Number(r.holding_days))
    );
    if (valid.length === 0) return null;
    const sum = valid.reduce((acc: number, r: any) => acc + Number(r.holding_days), 0);
    return Math.round(sum / valid.length);
  }, [data]);

  const latestTx = data?.timeline && data.timeline.length > 0 ? data.timeline[0] : null;
  const dipInfo = useMemo(() => {
    if (!latestTx || data?.ltp == null) return null;
    const txPrice = latestTx.price || 0;
    const ltp = data.ltp || 0;
    const dip = ltp - txPrice;
    const dipPct = txPrice > 0 ? (dip / txPrice) * 100 : 0;
    return {
      type: latestTx.buy_sell === 'BUY' ? 'Buy' : 'Sell',
      price: txPrice,
      dip,
      dipPct
    };
  }, [latestTx, data]);

  const nextSettlementInfo = useMemo(() => {
    if (!data || data.ltp == null) return null;
    const targetTx = (data.timeline ?? []).find((t: any) => {
      if (!data?.highlight_date || !t.date) return false;
      const dateMatch = t.date.split('T')[0] === data.highlight_date.split('T')[0] && t.buy_sell === 'BUY';
      if (!dateMatch) return false;
      if (data.highlight_broker && t.broker) {
        return t.broker.toLowerCase() === data.highlight_broker.toLowerCase();
      }
      return true;
    });
    const lifoPrice = data.highlight_price ?? targetTx?.price;
    if (!lifoPrice || lifoPrice <= 0) return null;
    const ltp = data.ltp || 0;
    const diff = ltp - lifoPrice;
    const pct = (diff / lifoPrice) * 100;
    return {
      price: lifoPrice,
      diff,
      pct
    };
  }, [data]);

  const highlightDateStr = useMemo(() => {
    if (!data?.highlight_date) return null;
    return data.highlight_date.split('T')[0].split(' ')[0];
  }, [data]);

  // ─── Chart label renderers ───────────────────────────────────────────────────

  const renderBuyLabel = (props: any) => {
    const { x, y, width, value, index } = props;
    if (!value || value === 0) return null;
    const isTarget = Boolean(highlightDateStr && chartData[index]?.date === highlightDateStr);
    return (
      <g>
        {isTarget && (
          <text
            x={x + width / 2}
            y={y - 26}
            fill="#eab308"
            fontSize={14}
            fontWeight={700}
            textAnchor="middle"
          >
            🎯
          </text>
        )}
        <text
          x={x + width / 2}
          y={y - 8}
          fill="#ffffff"
          fontSize={16.9}
          fontWeight={isTarget ? 700 : 600}
          textAnchor="middle"
        >
          {`${value}`}
        </text>
      </g>
    );
  };

  const renderSellLabel = (props: any) => {
    const { x, y, width, value } = props;
    if (!value || value === 0) return null;
    return (
      <text
        x={x + width / 2}
        y={y - 8}
        fill="#ffffff"
        fontSize={16.9}
        fontWeight={600}
        textAnchor="middle"
      >
        {`${value}`}
      </text>
    );
  };

  const renderBuyPriceLabel = (props: any) => {
    const { x, y, width, value, index } = props;
    if (!value || value === 0) return null;
    const isTarget = Boolean(highlightDateStr && chartData[index]?.date === highlightDateStr);
    return (
      <g>
        {isTarget && (
          <text
            x={x + width / 2}
            y={y - 24}
            fill="#eab308"
            fontSize={14}
            fontWeight={700}
            textAnchor="middle"
          >
            🎯
          </text>
        )}
        <text
          x={x + width / 2}
          y={y - 8}
          fill="#ffffff"
          fontSize={14.3}
          fontWeight={isTarget ? 700 : 600}
          textAnchor="middle"
        >
          {`₹${Math.round(value).toLocaleString('en-IN')}`}
        </text>
      </g>
    );
  };

  const renderSellPriceLabel = (props: any) => {
    const { x, y, width, value } = props;
    if (!value || value === 0) return null;
    return (
      <text
        x={x + width / 2}
        y={y - 8}
        fill="#ffffff"
        fontSize={14.3}
        fontWeight={600}
        textAnchor="middle"
      >
        {`₹${Math.round(value).toLocaleString('en-IN')}`}
      </text>
    );
  };

  const formatCompactINR = (val: number) => {
    const absVal = Math.abs(val);
    if (absVal >= 10000000) {
      return `₹${(val / 10000000).toFixed(2)}Cr`;
    }
    if (absVal >= 100000) {
      return `₹${(val / 100000).toFixed(2)}L`;
    }
    if (absVal >= 1000) {
      return `₹${(val / 1000).toFixed(1)}K`;
    }
    return `₹${Math.round(val).toLocaleString('en-IN')}`;
  };

  const renderCumulativeLabel = (props: any) => {
    const { x, y, value, index } = props;
    if (value == null) return null;
    const isTarget = Boolean(highlightDateStr && chartData[index]?.date === highlightDateStr);
    const labelText = cumChartMode === 'qty'
      ? `${value}`
      : formatCompactINR(Number(value));
    return (
      <g>
        {isTarget && (
          <text
            x={x}
            y={y - 26}
            fill="#eab308"
            fontSize={14}
            fontWeight={700}
            textAnchor="middle"
          >
            🎯
          </text>
        )}
        <text
          x={x}
          y={y - 10}
          fill={isTarget ? '#eab308' : '#e2e8f0'}
          fontSize={12.5}
          fontWeight={isTarget ? 700 : 600}
          textAnchor="middle"
        >
          {labelText}
        </text>
      </g>
    );
  };

  const renderCumulativeDot = (props: any) => {
    const { cx, cy, payload } = props;
    if (cx == null || cy == null || !payload) return null;
    const isTarget = Boolean(highlightDateStr && payload.date === highlightDateStr);
    const isNetSell = payload.sellQty > payload.buyQty;
    const dotColor = isTarget ? '#eab308' : isNetSell ? '#ef4444' : '#10b981';
    return (
      <circle
        key={`cum-dot-${payload.date}`}
        cx={cx}
        cy={cy}
        r={isTarget ? 6 : 4.5}
        fill={dotColor}
        stroke="#0f172a"
        strokeWidth={1.5}
      />
    );
  };

  const CumulativeTooltip = ({ active, payload }: any) => {
    if (active && payload && payload.length) {
      const item = payload[0].payload;
      return (
        <Box sx={{
          background: '#161824',
          border: '1px solid #2a2e43',
          borderRadius: 2,
          p: 1.5,
          boxShadow: '0 4px 20px rgba(0,0,0,0.5)'
        }}>
          <Typography variant="body2" sx={{ fontWeight: 700, mb: 0.75, color: '#cbd5e1' }}>
            {fmtDate(item.date)}
          </Typography>
          <Typography variant="body2" sx={{ color: '#38bdf8', fontWeight: 700 }}>
            Holding Value (Invested): {fmt(item.cumInvestedValue)}
          </Typography>
          <Typography variant="body2" sx={{ color: '#a78bfa', fontWeight: 600 }}>
            Holding Value (at Tx Price): {fmt(item.cumMarketValue)}
          </Typography>
          <Typography variant="body2" sx={{ color: '#f8fafc', fontWeight: 600, mb: 0.5 }}>
            Cumulative Shares Held: {item.cumQty}
          </Typography>
          {item.buyQty > 0 && (
            <Typography variant="body2" sx={{ color: '#10b981', fontWeight: 600, fontSize: 12 }}>
              + Bought: {item.buyQty} shares {item.buyPrice > 0 ? `@ ${fmt(Math.round(item.buyPrice))} (${fmt(Math.round(item.buyValue || 0))})` : ''}
            </Typography>
          )}
          {item.sellQty > 0 && (
            <Typography variant="body2" sx={{ color: '#ef4444', fontWeight: 600, fontSize: 12 }}>
              - Sold: {item.sellQty} shares {item.sellPrice > 0 ? `@ ${fmt(Math.round(item.sellPrice))} (${fmt(Math.round(item.sellValue || 0))})` : ''}
            </Typography>
          )}
        </Box>
      );
    }
    return null;
  };

  const CustomTooltip = ({ active, payload }: any) => {
    if (active && payload && payload.length) {
      const item = payload[0].payload;
      return (
        <Box sx={{
          background: '#161824',
          border: '1px solid #2a2e43',
          borderRadius: 2,
          p: 1.5,
          boxShadow: '0 4px 20px rgba(0,0,0,0.5)'
        }}>
          <Typography variant="body2" sx={{ fontWeight: 700, mb: 1, color: '#cbd5e1' }}>
            {fmtDate(item.date)}
          </Typography>
          {item.buyQty > 0 && (
            <Typography variant="body2" sx={{ color: '#10b981', fontWeight: 600 }}>
              Bought: {item.buyQty} shares {item.buyPrice > 0 ? `@ ${fmt(Math.round(item.buyPrice))}` : ''}
            </Typography>
          )}
          {item.sellQty > 0 && (
            <Typography variant="body2" sx={{ color: '#ef4444', fontWeight: 600 }}>
              Sold: {item.sellQty} shares {item.sellPrice > 0 ? `@ ${fmt(Math.round(item.sellPrice))}` : ''}
            </Typography>
          )}
          {item.pnl !== 0 && item.pnl != null && (
            <Typography variant="body2" sx={{ color: item.pnl >= 0 ? '#10b981' : '#ef4444', fontWeight: 700, mt: 0.5 }}>
              Realized P&L: {item.pnl >= 0 ? '+' : ''}₹{Number(item.pnl).toLocaleString('en-IN', { maximumFractionDigits: 2 })}
            </Typography>
          )}
          {item.holdingDays !== null && item.holdingDays !== undefined && (
            <Typography variant="body2" color="text.secondary" sx={{ fontSize: 11, mt: 0.5 }}>
              Avg Holding: {Math.round(item.holdingDays)} days
            </Typography>
          )}
        </Box>
      );
    }
    return null;
  };

  // ─── Loading / Error states ──────────────────────────────────────────────────

  if (loading) return (
    <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 400 }}>
      <CircularProgress />
    </Box>
  );

  if (error) return (
    <Box>
      <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ mb: 2 }}>Back</Button>
      <Typography color="error">{error}</Typography>
    </Box>
  );

  const unrealizedPct = data?.avg_price > 0 ? ((data.ltp - data.avg_price) / data.avg_price * 100) : 0;

  const isTargetLot = (t: any) => {
    if (!data?.highlight_date || !t.date) return false;
    const dateMatch = t.date.split('T')[0] === data.highlight_date.split('T')[0] && t.buy_sell === 'BUY';
    if (!dateMatch) return false;
    if (data.highlight_broker && t.broker) {
      return t.broker.toLowerCase() === data.highlight_broker.toLowerCase();
    }
    return true;
  };

  return (
    <Box className="fade-in">
      {/* Top Header Navigation */}
      <Box sx={{ mb: 3, display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 2 }}>
        <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ textTransform: 'none' }}>
          Back to Holdings
        </Button>

        {scripList && scripList.length > 0 && onSelectScrip && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <IconButton
              onClick={handlePrev}
              disabled={currentIndex <= 0}
              sx={{ color: 'text.primary', '&.Mui-disabled': { color: 'text.disabled' } }}
            >
              <ArrowBackIosNewIcon fontSize="small" />
            </IconButton>

            <FormControl size="small" sx={{ minWidth: 220 }}>
              <InputLabel id="stock-select-label">Select Stock</InputLabel>
              <Select
                labelId="stock-select-label"
                value={scrip}
                label="Select Stock"
                onChange={(e) => onSelectScrip(e.target.value as string)}
                sx={{ borderRadius: 2 }}
              >
                {scripList.map((s) => (
                  <MenuItem key={s} value={s}>{s}</MenuItem>
                ))}
              </Select>
            </FormControl>

            <IconButton
              onClick={handleNext}
              disabled={currentIndex >= scripList.length - 1}
              sx={{ color: 'text.primary', '&.Mui-disabled': { color: 'text.disabled' } }}
            >
              <ArrowForwardIosIcon fontSize="small" />
            </IconButton>
          </Box>
        )}
      </Box>

      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5, mb: 0.5 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, flexWrap: 'wrap' }}>
          <Typography variant="h5" sx={{ fontWeight: 700 }}>{scrip}</Typography>
          {renderScreenerActions(scrip)}
          {onRunBacktest && (
            <Tooltip title="Run LIFO Grid / Dip-Buying historical backtest from Jan 1, 2025 to today" arrow>
              <Button
                variant="contained"
                size="small"
                startIcon={<ScienceIcon sx={{ fontSize: 17 }} />}
                onClick={() => onRunBacktest(scrip)}
                sx={{
                  ml: 0.75,
                  height: 30,
                  px: 1.75,
                  borderRadius: 1.5,
                  fontWeight: 700,
                  fontSize: 12.5,
                  textTransform: 'none',
                  background: 'linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%)',
                  boxShadow: '0 2px 10px rgba(139, 92, 246, 0.35)',
                  '&:hover': {
                    background: 'linear-gradient(135deg, #4f46e5 0%, #7c3aed 100%)',
                  },
                }}
              >
                BackTesting
              </Button>
            </Tooltip>
          )}
        </Box>
      </Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>Stock Summary & Settlement History</Typography>

      {/* Summary Cards (2 Lines: 7 on Line 1, 6 on Line 2) */}
      <Grid container spacing={1.5} sx={{ mb: 2.5 }}>
        {[
          { label: 'Current Qty', val: data.current_quantity, color: '#2962ff', highlight: false, mdSize: 12 / 7 },
          { label: 'Avg Buy Price', val: fmt(data.avg_price), color: '#94a3b8', highlight: false, mdSize: 12 / 7 },
          { label: 'LTP', val: fmt(data.ltp), color: '#06b6d4', highlight: false, mdSize: 12 / 7 },
          {
            label: 'LTP % Change',
            val: `${Number(data.change_in_ltp_pct ?? 0) >= 0 ? '+' : ''}${Number(data.change_in_ltp_pct ?? 0).toFixed(2)}%`,
            color: Number(data.change_in_ltp_pct ?? 0) >= 0 ? '#10b981' : '#ef4444',
            highlight: false,
            mdSize: 12 / 7
          },
          { label: 'Market Value', val: fmt(data.current_value), color: '#8b5cf6', highlight: true, mdSize: 12 / 7 },
          { label: 'Unrealized P&L', val: `${data.unrealized_pnl >= 0 ? '+' : ''}${fmt(data.unrealized_pnl)}`, color: data.unrealized_pnl >= 0 ? '#10b981' : '#ef4444', highlight: false, mdSize: 12 / 7 },
          { label: 'Return %', val: `${unrealizedPct >= 0 ? '+' : ''}${unrealizedPct.toFixed(2)}%`, color: unrealizedPct >= 0 ? '#10b981' : '#ef4444', highlight: false, mdSize: 12 / 7 },
          { label: 'Realized Profit', val: fmt(data.realized_profit), color: '#10b981', highlight: true, mdSize: 2 },
          { label: 'Realized Loss', val: `-${fmt(data.realized_loss)}`, color: '#ef4444', highlight: false, mdSize: 2 },
          { label: 'Total Return %', val: `${totalReturnPct >= 0 ? '+' : ''}${totalReturnPct.toFixed(2)}%`, color: totalReturnPct >= 0 ? '#10b981' : '#ef4444', highlight: true, mdSize: 2 },
          { label: 'Avg. Holding Days', val: avgHoldingDays != null ? `${avgHoldingDays}d` : '—', color: '#f59e0b', highlight: false, mdSize: 2 },
          { label: 'Current PE', val: data.current_pe != null ? Number(data.current_pe).toFixed(2) : '—', color: '#f59e0b', highlight: false, mdSize: 2 },
          { label: '3Y Avg PE', val: data.avg_pe_3y != null ? Number(data.avg_pe_3y).toFixed(2) : '—', color: '#ec4899', highlight: false, mdSize: 2 },
        ].map(c => (
          <Grid size={{ xs: 6, sm: 4, md: c.mdSize }} key={c.label}>
            <Card sx={{ background: 'rgba(22,24,36,0.7)', border: '1px solid #2a2e43', borderRadius: 2 }}>
              <CardContent sx={{ p: 1.5, '&:last-child': { pb: 1.5 } }}>
                <Typography
                  variant="caption"
                  sx={{
                    textTransform: 'uppercase',
                    letterSpacing: 0.7,
                    fontSize: 9.5,
                    display: 'block',
                    whiteSpace: 'nowrap',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    color: c.highlight ? '#eab308' : 'text.secondary',
                  }}
                >
                  {c.highlight && (
                    <span style={{ fontSize: '125%', lineHeight: 1, marginRight: 3 }}>💡</span>
                  )}
                  {c.label}
                </Typography>
                <Typography variant="subtitle1" sx={{ fontWeight: 700, fontSize: '1.1rem', color: c.color, lineHeight: 1.35 }}>
                  {c.val}
                </Typography>
              </CardContent>
            </Card>
          </Grid>
        ))}
      </Grid>

      {/* Chart Section */}
      {(chartData.length > 0 || dailyTrendChartData.length > 0 || dailyTrendLoading) && (
        <Card sx={{ background: 'rgba(22,24,36,0.7)', border: '1px solid #2a2e43', borderRadius: 2, mb: 3 }}>
          <CardContent sx={{ p: 3 }}>
            <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 3, flexWrap: 'wrap', gap: 2, borderBottom: '1px solid #2a2e43', pb: 1 }}>
              <Tabs
                value={chartTab}
                onChange={(_, v) => setChartTab(v)}
                sx={{
                  minHeight: 40,
                  '& .MuiTabs-indicator': { backgroundColor: '#2962ff', height: 2.5, borderRadius: 2 },
                }}
              >
                <Tab
                  label="Daily Trend"
                  sx={{
                    minHeight: 40,
                    textTransform: 'none',
                    fontWeight: 600,
                    fontSize: 15,
                    color: chartTab === 0 ? '#f8fafc' : '#64748b',
                    '&.Mui-selected': { color: '#f8fafc' },
                    px: 1.5,
                  }}
                />
                <Tab
                  label="Transaction Flow & Realized Profitability"
                  sx={{
                    minHeight: 40,
                    textTransform: 'none',
                    fontWeight: 600,
                    fontSize: 15,
                    color: chartTab === 1 ? '#f8fafc' : '#64748b',
                    '&.Mui-selected': { color: '#f8fafc' },
                    px: 1.5,
                  }}
                />
                <Tab
                  label="Cumulative Holding Value Trend"
                  sx={{
                    minHeight: 40,
                    textTransform: 'none',
                    fontWeight: 600,
                    fontSize: 15,
                    color: chartTab === 2 ? '#f8fafc' : '#64748b',
                    '&.Mui-selected': { color: '#f8fafc' },
                    px: 1.5,
                  }}
                />
              </Tabs>

              {chartTab === 0 ? (
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, fontSize: 12 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                      <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: '#10b981', border: '1.5px solid #fff' }} />
                      <span style={{ color: '#cbd5e1', fontWeight: 600 }}>Buy ({dailyTrendCounts.buys})</span>
                    </Box>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                      <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: '#f43f5e', border: '1.5px solid #fff' }} />
                      <span style={{ color: '#cbd5e1', fontWeight: 600 }}>Sell ({dailyTrendCounts.sells})</span>
                    </Box>
                  </Box>
                  <Box sx={{ display: 'flex', gap: 0.5 }}>
                    {(['3M', '6M', '1Y', 'ALL'] as const).map((r) => (
                      <Chip
                        key={r}
                        label={r === 'ALL' ? 'All' : r}
                        size="small"
                        clickable
                        onClick={() => setDailyTrendRange(r)}
                        sx={{
                          height: 24,
                          fontSize: 11.5,
                          fontWeight: 700,
                          bgcolor: dailyTrendRange === r ? '#2962ff' : 'rgba(255,255,255,0.05)',
                          color: dailyTrendRange === r ? '#fff' : '#94a3b8',
                        }}
                      />
                    ))}
                  </Box>
                </Box>
              ) : chartTab === 1 ? (
                <RadioGroup
                  row
                  value={chartMode}
                  onChange={(e) => setChartMode(e.target.value as 'qty' | 'price')}
                  sx={{ color: 'text.secondary' }}
                >
                  <FormControlLabel
                    value="qty"
                    control={<Radio size="small" sx={{ color: 'rgba(255,255,255,0.3)', '&.Mui-checked': { color: '#2962ff' } }} />}
                    label={<Typography variant="body2" sx={{ fontWeight: 500 }}>Quantity</Typography>}
                  />
                  <FormControlLabel
                    value="price"
                    control={<Radio size="small" sx={{ color: 'rgba(255,255,255,0.3)', '&.Mui-checked': { color: '#2962ff' } }} />}
                    label={<Typography variant="body2" sx={{ fontWeight: 500 }}>Price</Typography>}
                  />
                </RadioGroup>
              ) : (
                <RadioGroup
                  row
                  value={cumChartMode}
                  onChange={(e) => setCumChartMode(e.target.value as 'invested' | 'market' | 'qty')}
                  sx={{ color: 'text.secondary' }}
                >
                  <FormControlLabel
                    value="invested"
                    control={<Radio size="small" sx={{ color: 'rgba(255,255,255,0.3)', '&.Mui-checked': { color: '#38bdf8' } }} />}
                    label={<Typography variant="body2" sx={{ fontWeight: 500 }}>Holding Value (Invested)</Typography>}
                  />
                  <FormControlLabel
                    value="market"
                    control={<Radio size="small" sx={{ color: 'rgba(255,255,255,0.3)', '&.Mui-checked': { color: '#a78bfa' } }} />}
                    label={<Typography variant="body2" sx={{ fontWeight: 500 }}>Value at Tx Price</Typography>}
                  />
                  <FormControlLabel
                    value="qty"
                    control={<Radio size="small" sx={{ color: 'rgba(255,255,255,0.3)', '&.Mui-checked': { color: '#10b981' } }} />}
                    label={<Typography variant="body2" sx={{ fontWeight: 500 }}>Quantity</Typography>}
                  />
                </RadioGroup>
              )}
            </Box>

            {chartTab === 0 ? (
              dailyTrendLoading ? (
                <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 340 }}>
                  <CircularProgress size={32} />
                </Box>
              ) : dailyTrendChartData.length > 0 ? (
                <ResponsiveContainer width="100%" height={340}>
                  <ComposedChart data={dailyTrendChartData} margin={{ top: 14, right: 20, left: 10, bottom: 10 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                    <XAxis
                      dataKey="date"
                      tickFormatter={(v) => {
                        const parts = String(v).split('-');
                        return parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0].slice(2)}` : v;
                      }}
                      tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                      minTickGap={35}
                    />
                    <YAxis
                      domain={['auto', 'auto']}
                      tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                      tickFormatter={(v) => `₹${Math.round(Number(v)).toLocaleString('en-IN')}`}
                      width={74}
                    />
                    <RechartsTooltip
                      content={({ active, payload }) => {
                        if (!active || !payload || !payload.length) return null;
                        const pt = payload[0].payload;
                        const dmaDiffPct =
                          pt.dma50 && pt.dma50 > 0 ? ((pt.close - pt.dma50) / pt.dma50) * 100 : null;
                        const parts = String(pt.date).split('-');
                        const dateDisp = parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0]}` : pt.date;

                        return (
                          <Box
                            sx={{
                              bgcolor: '#161824',
                              border: '1px solid #2a2e43',
                              borderRadius: 1.5,
                              px: 1.75,
                              py: 1.25,
                              boxShadow: '0 8px 24px rgba(0,0,0,0.55)',
                            }}
                          >
                            <Typography sx={{ fontWeight: 800, color: '#f8fafc', fontSize: 13, mb: 0.5 }}>
                              {dateDisp}
                            </Typography>
                            <Typography sx={{ fontSize: 12.5, color: '#38bdf8', fontWeight: 700 }}>
                              Close: ₹{Number(pt.close).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            </Typography>
                            {pt.dma50 != null && (
                              <Typography sx={{ fontSize: 12.5, color: '#f59e0b' }}>
                                50-DMA: ₹{Number(pt.dma50).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                {dmaDiffPct != null && (
                                  <span style={{ color: dmaDiffPct >= 0 ? '#10b981' : '#ef4444', marginLeft: 6, fontWeight: 700 }}>
                                    ({dmaDiffPct >= 0 ? '+' : ''}{dmaDiffPct.toFixed(1)}%)
                                  </span>
                                )}
                              </Typography>
                            )}
                            {pt.buyQty > 0 && (
                              <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                <Typography sx={{ fontSize: 12.5, fontWeight: 800, color: '#10b981' }}>
                                  ▲ Bought {pt.buyQty} shares @ ₹{Number(pt.buyAvgPrice).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                </Typography>
                                <Typography sx={{ fontSize: 11.5, color: '#94a3b8' }}>
                                  Value: {fmt(Math.round(pt.buyVal))}{pt.buyBrokers.length ? ` • ${pt.buyBrokers.join(', ')}` : ''}
                                </Typography>
                              </Box>
                            )}
                            {pt.sellQty > 0 && (
                              <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                <Typography sx={{ fontSize: 12.5, fontWeight: 800, color: '#f43f5e' }}>
                                  ▼ Sold {pt.sellQty} shares @ ₹{Number(pt.sellAvgPrice).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                </Typography>
                                <Typography sx={{ fontSize: 11.5, color: '#94a3b8' }}>
                                  Value: {fmt(Math.round(pt.sellVal))}{pt.sellBrokers.length ? ` • ${pt.sellBrokers.join(', ')}` : ''}
                                </Typography>
                              </Box>
                            )}
                          </Box>
                        );
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: 12.5, paddingTop: 6 }} />
                    <Line
                      type="monotone"
                      dataKey="dma50"
                      name="50-DMA"
                      stroke="#f59e0b"
                      strokeWidth={1.8}
                      strokeDasharray="5 4"
                      dot={false}
                      isAnimationActive={false}
                    />
                    <Line
                      type="monotone"
                      dataKey="close"
                      name="Close Price (₹)"
                      stroke="#38bdf8"
                      strokeWidth={2}
                      dot={renderDailyTrendDot}
                      activeDot={{ r: 5, fill: '#38bdf8', stroke: '#fff', strokeWidth: 1.5 }}
                      isAnimationActive={false}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              ) : (
                <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 320 }}>
                  <Typography variant="body2" color="text.secondary">
                    Daily price history not available for {scrip}.
                  </Typography>
                </Box>
              )
            ) : chartTab === 1 ? (
              <ResponsiveContainer width="100%" height={320}>
                <BarChart data={chartData} margin={{ top: 36, right: 20, left: 10, bottom: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                  <XAxis
                    dataKey="date"
                    tickFormatter={v => {
                      const parts = v.split('-');
                      return parts.length === 3 ? `${parts[2]}/${parts[1]}` : v;
                    }}
                    tick={{ fill: '#94a3b8', fontSize: 11 }}
                  />
                  <YAxis
                    domain={chartMode === 'price' ? priceYDomain : [0, 'auto']}
                    label={{
                      value: chartMode === 'qty' ? 'Shares (Qty)' : 'Price (₹)',
                      angle: -90,
                      position: 'insideLeft',
                      offset: 0,
                      style: { fill: '#94a3b8', fontSize: 12 }
                    }}
                    tick={{ fill: '#94a3b8', fontSize: 11 }}
                    tickFormatter={chartMode === 'price' ? (v) => `₹${Math.round(v).toLocaleString('en-IN')}` : undefined}
                    width={70}
                  />
                  <RechartsTooltip content={<CustomTooltip />} cursor={{ fill: 'transparent' }} />
                  {chartMode === 'qty' ? (
                    <>
                      <Bar dataKey="buyQty" name="Bought Qty" fill="#10b981" radius={[4, 4, 0, 0]} barSize={20} isAnimationActive={false}>
                        {chartData.map((entry, idx) => (
                          <Cell
                            key={`buy-qty-${idx}`}
                            fill={highlightDateStr && entry.date === highlightDateStr ? '#eab308' : '#10b981'}
                          />
                        ))}
                        <LabelList dataKey="buyQty" content={renderBuyLabel} />
                      </Bar>
                      <Bar dataKey="sellQty" name="Sold Qty" fill="#ef4444" radius={[4, 4, 0, 0]} barSize={20} isAnimationActive={false}>
                        <LabelList dataKey="sellQty" content={renderSellLabel} />
                      </Bar>
                    </>
                  ) : (
                    <>
                      <Bar dataKey="buyPrice" name="Bought Price" fill="#10b981" radius={[4, 4, 0, 0]} barSize={20} isAnimationActive={false}>
                        {chartData.map((entry, idx) => (
                          <Cell
                            key={`buy-price-${idx}`}
                            fill={highlightDateStr && entry.date === highlightDateStr ? '#eab308' : '#10b981'}
                          />
                        ))}
                        <LabelList dataKey="buyPrice" content={renderBuyPriceLabel} />
                      </Bar>
                      <Bar dataKey="sellPrice" name="Sold Price" fill="#ef4444" radius={[4, 4, 0, 0]} barSize={20} isAnimationActive={false}>
                        <LabelList dataKey="sellPrice" content={renderSellPriceLabel} />
                      </Bar>
                    </>
                  )}
                </BarChart>
              </ResponsiveContainer>
            ) : (
              <ResponsiveContainer width="100%" height={320}>
                <LineChart data={chartData} margin={{ top: 36, right: 28, left: 16, bottom: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                  <XAxis
                    dataKey="date"
                    tickFormatter={v => {
                      const parts = v.split('-');
                      return parts.length === 3 ? `${parts[2]}/${parts[1]}` : v;
                    }}
                    tick={{ fill: '#94a3b8', fontSize: 11 }}
                  />
                  <YAxis
                    domain={[0, 'auto']}
                    label={{
                      value: cumChartMode === 'qty' ? 'Cumulative Shares (Qty)' : 'Holding Value (₹)',
                      angle: -90,
                      position: 'insideLeft',
                      offset: -4,
                      style: { fill: '#94a3b8', fontSize: 12 }
                    }}
                    tick={{ fill: '#94a3b8', fontSize: 11 }}
                    tickFormatter={cumChartMode === 'qty' ? undefined : (v) => formatCompactINR(Number(v))}
                    width={78}
                  />
                  <RechartsTooltip content={<CumulativeTooltip />} />
                  <Line
                    type="monotone"
                    dataKey={
                      cumChartMode === 'invested'
                        ? 'cumInvestedValue'
                        : cumChartMode === 'market'
                        ? 'cumMarketValue'
                        : 'cumQty'
                    }
                    name={
                      cumChartMode === 'invested'
                        ? 'Holding Value (Invested)'
                        : cumChartMode === 'market'
                        ? 'Holding Value (at Tx Price)'
                        : 'Cumulative Qty'
                    }
                    stroke={
                      cumChartMode === 'invested'
                        ? '#38bdf8'
                        : cumChartMode === 'market'
                        ? '#a78bfa'
                        : '#10b981'
                    }
                    strokeWidth={2.5}
                    dot={renderCumulativeDot}
                    activeDot={{ r: 7, stroke: '#fff', strokeWidth: 2 }}
                    isAnimationActive={false}
                  >
                    <LabelList
                      dataKey={
                        cumChartMode === 'invested'
                          ? 'cumInvestedValue'
                          : cumChartMode === 'market'
                          ? 'cumMarketValue'
                          : 'cumQty'
                      }
                      content={renderCumulativeLabel}
                    />
                  </Line>
                </LineChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>
      )}

      {/* ── Details Sections: 3-column grid ─────────────────────────────────────── */}
      {/*   Col 1: Broker Holdings (top) + Active Targets (bottom)                  */}
      {/*   Col 2: Transaction Timeline                                              */}
      {/*   Col 3: Settlement History                                                */}
      <Box sx={{
        display: 'grid',
        gridTemplateColumns: { xs: '1fr', md: '2.2fr 2.5fr 3.3fr' },
        gap: 2,
        mb: 3,
        alignItems: 'stretch'
      }}>

        {/* ── Column 1: Broker Holdings (top) + Active Targets (bottom) ── */}
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>

          {/* Broker Holdings Card */}
          <Card sx={{ background: 'rgba(22,24,36,0.7)', border: '1px solid #2a2e43', borderRadius: 2, flexShrink: 0 }}>
            <CardContent sx={{ p: 3 }}>
              <Typography variant="h6" sx={{ fontWeight: 600, mb: 2 }}>Broker Holdings</Typography>
              <Box sx={{ pr: 0.5 }}>
                {dipInfo ? (() => {
                  const dipValFormatted = dipInfo.dip >= 0
                    ? `+₹${dipInfo.dip.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                    : `-₹${Math.abs(dipInfo.dip).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
                  const dipPctFormatted = `${dipInfo.dipPct >= 0 ? '+' : ''}${dipInfo.dipPct.toFixed(2)}%`;
                  return (
                    <Typography
                      sx={{
                        fontSize: '18px',
                        fontWeight: 700,
                        color: dipInfo.dip >= 0 ? '#10b981' : '#ef4444'
                      }}
                    >
                      {dipInfo.type} | {dipValFormatted} | {dipPctFormatted}
                    </Typography>
                  );
                })() : (
                  <Typography color="text.secondary" variant="body2" sx={{ fontSize: '18px' }}>
                    No recent transaction info
                  </Typography>
                )}

                {nextSettlementInfo && (() => {
                  const diffValFormatted = nextSettlementInfo.diff >= 0
                    ? `+₹${nextSettlementInfo.diff.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                    : `-₹${Math.abs(nextSettlementInfo.diff).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
                  const pctFormatted = `${nextSettlementInfo.pct >= 0 ? '+' : ''}${nextSettlementInfo.pct.toFixed(2)}%`;
                  return (
                    <Typography
                      sx={{
                        fontSize: '18px',
                        fontWeight: 700,
                        mt: 1,
                        color: nextSettlementInfo.diff >= 0 ? '#10b981' : '#ef4444'
                      }}
                    >
                      Next settlement | {diffValFormatted} | {pctFormatted}
                    </Typography>
                  );
                })()}
              </Box>
            </CardContent>
          </Card>

          {/* ── Bottom-Left Tabbed Card: Active Targets + Attachments & Comments ── */}
          <Card sx={{ background: 'rgba(22,24,36,0.7)', border: '1px solid #2a2e43', borderRadius: 2, flex: 1, display: 'flex', flexDirection: 'column', minHeight: 300 }}>

            {/* Tab header */}
            <Box sx={{ borderBottom: '1px solid #2a2e43', px: 1, pt: 1 }}>
              <Tabs
                value={bottomTab}
                onChange={(_, v) => setBottomTab(v)}
                sx={{
                  minHeight: 38,
                  '& .MuiTabs-indicator': { backgroundColor: '#2962ff', height: 2.5, borderRadius: 2 },
                }}
              >
                <Tab
                  icon={<TrackChangesIcon sx={{ fontSize: 15, mr: 0.5 }} />}
                  iconPosition="start"
                  label="Active Targets"
                  sx={{
                    minHeight: 38,
                    textTransform: 'none',
                    fontWeight: 600,
                    fontSize: 13,
                    color: bottomTab === 0 ? '#f8fafc' : '#64748b',
                    '&.Mui-selected': { color: '#f8fafc' },
                    px: 1.5,
                  }}
                />
                <Tab
                  icon={<AttachFileIcon sx={{ fontSize: 15, mr: 0.5 }} />}
                  iconPosition="start"
                  label={
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                      <span>Attachments &amp; Comments</span>
                      {attachments.length > 0 && (
                        <Box
                          component="span"
                          sx={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            minWidth: 17,
                            height: 17,
                            px: 0.4,
                            borderRadius: '9px',
                            fontSize: 10,
                            fontWeight: 800,
                            lineHeight: 1,
                            bgcolor: bottomTab === 1 ? '#2962ff' : 'rgba(41,98,255,0.35)',
                            color: '#fff',
                            letterSpacing: 0,
                            transition: 'background 0.2s',
                          }}
                        >
                          {attachments.length}
                        </Box>
                      )}
                    </Box>
                  }
                  sx={{
                    minHeight: 38,
                    textTransform: 'none',
                    fontWeight: 600,
                    fontSize: 13,
                    color: bottomTab === 1 ? '#f8fafc' : '#64748b',
                    '&.Mui-selected': { color: '#f8fafc' },
                    px: 1.5,
                  }}
                />
              </Tabs>
            </Box>

            <CardContent sx={{ p: 2.5, display: 'flex', flexDirection: 'column', flex: 1, overflow: 'hidden' }}>

              {/* ─── TAB 0: Active Targets ────────────────────────────── */}
              {bottomTab === 0 && (
                <>
                  {/* Header row with +Add Target button */}
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
                    <Typography variant="subtitle2" sx={{ fontWeight: 600, color: 'text.secondary', fontSize: 12, textTransform: 'uppercase', letterSpacing: 0.8 }}>
                      {scripTargets.length} Target{scripTargets.length !== 1 ? 's' : ''} set
                    </Typography>
                    <Button
                      id="add-target-btn-details"
                      startIcon={<AddIcon />}
                      variant="contained"
                      size="small"
                      onClick={openCreateDialog}
                      sx={{ borderRadius: 2, textTransform: 'none', fontSize: 12 }}
                    >
                      Add Target
                    </Button>
                  </Box>

                  {/* Target list */}
                  <Box sx={{ overflowY: 'auto', pr: 0.5, flex: 1, maxHeight: 380 }}>
                    {scripTargets.length > 0 ? scripTargets.map((t: any) => {
                      const bookmarkColor = t.bookmark
                        ? ({ red: '#ef4444', orange: '#f59e0b', yellow: '#eab308', green: '#10b981', blue: '#2962ff' }[t.bookmark as string] || '#64748b')
                        : null;
                      return (
                        <Box key={t.id} sx={{ mb: 2, pb: 1.5, borderBottom: '1px solid #2a2e43' }}>
                          {/* Row 1: chips + date + action icons */}
                          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
                            <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center', flexWrap: 'wrap' }}>
                              <Chip
                                label={t.type}
                                size="small"
                                sx={{
                                  bgcolor: t.type === 'Buy' ? 'rgba(16,185,129,0.15)' : 'rgba(239,68,68,0.15)',
                                  color: t.type === 'Buy' ? '#10b981' : '#ef4444',
                                  fontWeight: 700, fontSize: 10
                                }}
                              />
                              {t.category && (
                                <Chip label={t.category} size="small" sx={{ bgcolor: 'rgba(41,98,255,0.1)', color: '#2962ff', fontSize: 10 }} />
                              )}
                              {bookmarkColor && <FlagIcon sx={{ fontSize: 14, color: bookmarkColor }} />}
                              {t.triggered && <Chip label="TRIGGERED" size="small" sx={{ bgcolor: 'rgba(16,185,129,0.2)', color: '#10b981', fontSize: 9, fontWeight: 800 }} />}
                            </Box>
                            {/* Date + Edit + Delete */}
                            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                              <Typography variant="caption" color="text.secondary">
                                {t.date ? new Date(t.date).toLocaleDateString('en-IN') : ''}
                              </Typography>
                              <Tooltip title="Edit target">
                                <IconButton
                                  size="small"
                                  onClick={() => openEditDialog(t)}
                                  sx={{ p: 0.3, color: '#64748b', '&:hover': { color: '#2962ff' } }}
                                >
                                  <EditIcon sx={{ fontSize: 14 }} />
                                </IconButton>
                              </Tooltip>
                              <Tooltip title="Delete target">
                                <IconButton
                                  size="small"
                                  color="error"
                                  onClick={() => handleDeleteTarget(t.id)}
                                  sx={{ p: 0.3 }}
                                >
                                  <DeleteIcon sx={{ fontSize: 14 }} />
                                </IconButton>
                              </Tooltip>
                            </Box>
                          </Box>

                          {/* Row 2: Target price + distance */}
                          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                            <Typography sx={{ fontSize: 14, fontWeight: 700, color: '#f8fafc' }}>
                              Target: {fmt(t.target_price)}
                            </Typography>
                            {t.distance_pct != null && (
                              <Typography sx={{
                                fontSize: 12, fontWeight: 600,
                                color: Math.abs(t.distance_pct) <= 5 ? '#10b981' : Math.abs(t.distance_pct) <= 15 ? '#f59e0b' : '#ef4444'
                              }}>
                                {t.distance_pct >= 0 ? '+' : ''}{t.distance_pct.toFixed(2)}% away
                              </Typography>
                            )}
                          </Box>

                          {/* Row 3: Comment */}
                          {t.comment && (
                            <Typography variant="body2" sx={{ color: '#94a3b8', fontSize: 12, mt: 0.5 }}>
                              {t.comment}
                            </Typography>
                          )}
                        </Box>
                      );
                    }) : (
                      <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 4 }}>
                        No targets set for this stock yet.<br />Click <strong>Add Target</strong> to create one.
                      </Typography>
                    )}
                  </Box>
                </>
              )}

              {/* ─── TAB 1: Attachments & Comments ───────────────────── */}
              {bottomTab === 1 && (
                <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, flex: 1, overflowY: 'auto' }}>

                  {/* PDF Attachment Manager */}
                  <Box>
                    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                        <PictureAsPdfIcon sx={{ color: '#ef4444', fontSize: 18 }} />
                        <Typography variant="subtitle2" sx={{ fontWeight: 700, fontSize: 13 }}>
                          Research Papers
                        </Typography>
                        <Chip
                          label={`${attachments.length}/3`}
                          size="small"
                          sx={{
                            bgcolor: attachments.length >= 3 ? 'rgba(239,68,68,0.15)' : 'rgba(41,98,255,0.12)',
                            color: attachments.length >= 3 ? '#ef4444' : '#2962ff',
                            fontWeight: 700, fontSize: 10
                          }}
                        />
                      </Box>
                      {/* Hidden file input */}
                      <input
                        ref={fileInputRef}
                        type="file"
                        accept=".pdf,application/pdf"
                        style={{ display: 'none' }}
                        onChange={handleAttachUpload}
                      />
                      <Tooltip title={attachments.length >= 3 ? 'Max 3 attachments reached' : 'Browse PDF file'}>
                        <span>
                          <Button
                            size="small"
                            startIcon={attachUploading ? <CircularProgress size={12} /> : <AttachFileIcon />}
                            variant="outlined"
                            disabled={attachments.length >= 3 || attachUploading}
                            onClick={() => fileInputRef.current?.click()}
                            sx={{
                              borderRadius: 2, textTransform: 'none', fontSize: 12,
                              borderColor: '#2a2e43', color: '#94a3b8',
                              '&:hover': { borderColor: '#2962ff', color: '#2962ff' }
                            }}
                          >
                            {attachUploading ? 'Uploading…' : 'Attach PDF'}
                          </Button>
                        </span>
                      </Tooltip>
                    </Box>

                    {/* Error message */}
                    {attachError && (
                      <Typography variant="caption" sx={{ color: '#ef4444', mb: 1, display: 'block' }}>
                        {attachError}
                      </Typography>
                    )}

                    {/* Attachment list */}
                    {attachments.length === 0 ? (
                      <Box sx={{
                        border: '1.5px dashed #2a2e43',
                        borderRadius: 2,
                        py: 3,
                        textAlign: 'center'
                      }}>
                        <PictureAsPdfIcon sx={{ color: '#2a2e43', fontSize: 32, mb: 0.5 }} />
                        <Typography variant="body2" color="text.secondary" sx={{ fontSize: 12 }}>
                          No PDFs attached yet.<br />Up to 3 research papers allowed.
                        </Typography>
                      </Box>
                    ) : (
                      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                        {attachments.map((a) => (
                          <Box
                            key={a.id}
                            sx={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: 1.5,
                              p: 1.2,
                              borderRadius: 1.5,
                              border: '1px solid #2a2e43',
                              background: 'rgba(41,98,255,0.04)',
                              transition: 'background 0.2s',
                              '&:hover': { background: 'rgba(41,98,255,0.1)' }
                            }}
                          >
                            <PictureAsPdfIcon sx={{ color: '#ef4444', fontSize: 20, flexShrink: 0 }} />
                            <Box sx={{ flex: 1, overflow: 'hidden' }}>
                              <Typography sx={{
                                fontSize: 12.5, fontWeight: 600, color: '#f8fafc',
                                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap'
                              }}>
                                {a.filename}
                              </Typography>
                              <Typography variant="caption" sx={{ color: '#64748b', fontSize: 10 }}>
                                {new Date(a.uploaded_at).toLocaleDateString('en-IN')}
                              </Typography>
                            </Box>
                            <Tooltip title="View PDF">
                              <IconButton
                                size="small"
                                onClick={() => handleAttachView(a.stored_filename, a.filename)}
                                sx={{ color: '#64748b', '&:hover': { color: '#2962ff' }, p: 0.4 }}
                              >
                                <VisibilityIcon sx={{ fontSize: 16 }} />
                              </IconButton>
                            </Tooltip>
                            <Tooltip title="Remove attachment">
                              <IconButton
                                size="small"
                                color="error"
                                onClick={() => handleAttachDelete(a.id)}
                                sx={{ p: 0.4 }}
                              >
                                <DeleteIcon sx={{ fontSize: 16 }} />
                              </IconButton>
                            </Tooltip>
                          </Box>
                        ))}
                      </Box>
                    )}
                  </Box>

                  <Divider sx={{ borderColor: '#2a2e43' }} />

                  {/* Research Notes */}
                  <Box sx={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1.5 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                        <NoteAltIcon sx={{ color: '#f59e0b', fontSize: 18 }} />
                        <Typography variant="subtitle2" sx={{ fontWeight: 700, fontSize: 13 }}>
                          Research Notes
                        </Typography>
                      </Box>
                      {noteSaving && (
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                          <CircularProgress size={10} sx={{ color: '#64748b' }} />
                          <Typography variant="caption" sx={{ color: '#64748b', fontSize: 10 }}>Saving…</Typography>
                        </Box>
                      )}
                      {!noteSaving && noteText && (
                        <Typography variant="caption" sx={{ color: '#10b981', fontSize: 10 }}>✓ Saved</Typography>
                      )}
                    </Box>
                    <TextField
                      multiline
                      fullWidth
                      minRows={8}
                      maxRows={16}
                      placeholder={`Write your research notes for ${scrip} here…\n\nCapture fundamentals, technicals, catalysts, or any insights that inform your investment thesis.`}
                      value={noteText}
                      onChange={(e) => handleNoteChange(e.target.value)}
                      sx={{
                        flex: 1,
                        '& .MuiOutlinedInput-root': {
                          background: 'rgba(15,17,28,0.6)',
                          borderRadius: 2,
                          fontSize: 13,
                          lineHeight: 1.65,
                          color: '#e2e8f0',
                          '& fieldset': { borderColor: '#2a2e43' },
                          '&:hover fieldset': { borderColor: '#3d4460' },
                          '&.Mui-focused fieldset': { borderColor: '#2962ff' },
                        },
                        '& .MuiInputBase-input::placeholder': { color: '#3d4460', fontSize: 12.5 },
                      }}
                    />
                  </Box>

                </Box>
              )}

            </CardContent>
          </Card>
        </Box>

        {/* ── Column 2: Transaction Timeline ── */}
        <Card sx={{ background: 'rgba(22,24,36,0.7)', border: '1px solid #2a2e43', borderRadius: 2, display: 'flex', flexDirection: 'column' }}>
          <CardContent sx={{ p: 3, display: 'flex', flexDirection: 'column', height: 'calc(100% - 48px)' }}>
            <Typography variant="h6" sx={{ fontWeight: 600, mb: 2 }}>Transaction Timeline</Typography>
            <Box sx={{ overflowY: 'auto', pr: 0.5, flex: 1, maxHeight: 600 }}>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    {['Date', 'Broker', 'Type', 'Qty', 'Price', '%age', 'Value'].map(h => (
                      <TableCell
                        key={h}
                        align={h === 'Price' || h === '%age' || h === 'Value' ? 'right' : 'left'}
                        sx={{ color: 'text.secondary', fontWeight: 600, fontSize: 11, py: 1, bgcolor: '#161824' }}
                      >
                        {h}
                      </TableCell>
                    ))}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {(() => {
                    const timelineList = data.timeline ?? [];
                    return timelineList.map((t: any, i: number) => {
                      const isTarget = isTargetLot(t);
                      const nextTx = i + 1 < timelineList.length ? timelineList[i + 1] : null;
                      const prevPrice = nextTx?.price;
                      let pctChangeNode = <span style={{ color: '#64748b' }}>—</span>;

                      if (prevPrice && prevPrice > 0 && typeof t.price === 'number') {
                        const pct = ((t.price - prevPrice) / prevPrice) * 100;
                        const isPositive = pct >= 0;
                        pctChangeNode = (
                          <span style={{ color: isPositive ? '#10b981' : '#ef4444', fontWeight: 600 }}>
                            {isPositive ? '+' : ''}{pct.toFixed(1)}%
                          </span>
                        );
                      }

                      return (
                        <TableRow 
                          key={i} 
                          sx={{ 
                            bgcolor: isTarget ? 'rgba(234,179,8,0.15)' : 'transparent',
                            borderLeft: isTarget ? '4px solid #eab308' : 'none',
                            '&:hover': { bgcolor: isTarget ? 'rgba(234,179,8,0.25)' : 'rgba(41,98,255,0.05)' } 
                          }}
                        >
                          <TableCell sx={{ fontSize: 12, fontWeight: isTarget ? 700 : 500, color: isTarget ? '#eab308' : 'inherit' }}>
                            {isTarget && <span style={{ marginRight: 4 }} title="Next LIFO Settlement Lot">🎯</span>}
                            {fmtDate(t.date)}
                          </TableCell>
                          <TableCell sx={{ fontSize: 12 }}>{t.broker}</TableCell>
                          <TableCell>
                            <Chip label={t.buy_sell} size="small"
                              sx={{ bgcolor: t.buy_sell === 'BUY' ? '#10b98122' : '#ef444422', color: t.buy_sell === 'BUY' ? '#10b981' : '#ef4444', fontWeight: 700, fontSize: 10 }} />
                          </TableCell>
                          <TableCell sx={{ fontSize: 12 }}>{t.quantity}</TableCell>
                          <TableCell align="right" sx={{ fontSize: 12 }}>{fmt(Math.round(t.price))}</TableCell>
                          <TableCell align="right" sx={{ fontSize: 12 }}>{pctChangeNode}</TableCell>
                          <TableCell align="right" sx={{ fontSize: 12 }}>{fmt(Math.round(t.quantity * t.price))}</TableCell>
                        </TableRow>
                      );
                    });
                  })()}
                </TableBody>
              </Table>
              {(data.timeline ?? []).length === 0 && (
                <Typography color="text.secondary" variant="body2" sx={{ textAlign: 'center', py: 2 }}>No transactions found</Typography>
              )}
            </Box>
          </CardContent>
        </Card>

        {/* ── Column 3: Settlement History & Mutual Funds ── */}
        <Card sx={{ background: 'rgba(22,24,36,0.7)', border: '1px solid #2a2e43', borderRadius: 2, display: 'flex', flexDirection: 'column' }}>
          {/* Tab header bar */}
          <Box sx={{ borderBottom: '1px solid #2a2e43', px: 2.5, pt: 1.5, flexShrink: 0 }}>
            <Tabs
              value={rightTab}
              onChange={(_, v) => setRightTab(v)}
              sx={{
                minHeight: 38,
                '& .MuiTabs-indicator': { backgroundColor: '#2962ff', height: 2.5, borderRadius: 2 },
              }}
            >
              <Tab
                label="Settlement History"
                sx={{
                  minHeight: 38,
                  textTransform: 'none',
                  fontWeight: 600,
                  fontSize: 13.5,
                  color: rightTab === 0 ? '#f8fafc' : '#64748b',
                  '&.Mui-selected': { color: '#f8fafc' },
                  px: 1.5,
                }}
              />
              <Tab
                label={
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                    <span>Mutual Funds</span>
                    {mfFunds.length > 0 && (
                      <Box
                        component="span"
                        sx={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          minWidth: 18,
                          height: 18,
                          px: 0.5,
                          borderRadius: '9px',
                          fontSize: 10,
                          fontWeight: 800,
                          lineHeight: 1,
                          bgcolor: rightTab === 1 ? '#2962ff' : 'rgba(167,139,250,0.28)',
                          color: rightTab === 1 ? '#fff' : '#c4b5fd',
                          transition: 'background 0.2s',
                        }}
                      >
                        {mfFunds.length}
                      </Box>
                    )}
                  </Box>
                }
                sx={{
                  minHeight: 38,
                  textTransform: 'none',
                  fontWeight: 600,
                  fontSize: 13.5,
                  color: rightTab === 1 ? '#f8fafc' : '#64748b',
                  '&.Mui-selected': { color: '#f8fafc' },
                  px: 1.5,
                }}
              />
            </Tabs>
          </Box>

          <CardContent sx={{ p: 3, display: 'flex', flexDirection: 'column', flex: 1, overflow: 'hidden' }}>
            {rightTab === 0 && (
              <Box sx={{ overflowY: 'auto', pr: 0.5, flex: 1, maxHeight: 600 }}>
                <Table size="small" stickyHeader>
                  <TableHead>
                    <TableRow>
                      {['Buy Date', 'Sell Date', 'Matched Qty', 'Buy Price', 'Sell Price', 'Holding Days', 'Return %age', 'P&L', 'Status'].map(h => (
                        <TableCell
                          key={h}
                          align={h === 'Buy Price' || h === 'Sell Price' || h === 'P&L' ? 'right' : 'left'}
                          sx={{ color: 'text.secondary', fontWeight: 600, fontSize: 11, py: 1, bgcolor: '#161824' }}
                        >
                          {h}
                        </TableCell>
                      ))}
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {(data.settlement_history ?? []).map((r: any, i: number) => (
                      <TableRow key={i} sx={{ borderLeft: `3px solid ${r.comment === 'Fully Settled' ? '#10b981' : r.comment === 'Partially Settled' ? '#f59e0b' : '#ef4444'}` }}>
                        <TableCell sx={{ fontSize: 12 }}>{fmtDate(r.buy_date)}</TableCell>
                        <TableCell sx={{ fontSize: 12 }}>{fmtDate(r.sell_date)}</TableCell>
                        <TableCell sx={{ fontSize: 12 }}>{r.qty ?? r.sum_of_qty}</TableCell>
                        <TableCell align="right" sx={{ fontSize: 12 }}>{fmt(Math.round(r.price))}</TableCell>
                        <TableCell align="right" sx={{ fontSize: 12 }}>{fmt(Math.round(r.average_of_price))}</TableCell>
                        <TableCell sx={{ fontSize: 12 }}>{r.holding_days != null ? `${r.holding_days}d` : '—'}</TableCell>
                        <TableCell sx={{ fontSize: 12, color: r.holding_days != null && r.price > 0 && calculateRowReturn(r) >= 0 ? '#10b981' : '#ef4444', fontWeight: 600 }}>
                          {r.holding_days != null && r.price > 0 ? (
                            `${calculateRowReturn(r) >= 0 ? '+' : ''}${calculateRowReturn(r).toFixed(2)}%`
                          ) : '—'}
                        </TableCell>
                        <TableCell align="right" sx={{ fontSize: 12, color: (r.pnl ?? 0) >= 0 ? '#10b981' : '#ef4444', fontWeight: 600 }}>
                          {r.pnl != null ? `${r.pnl >= 0 ? '+' : ''}${fmt(Math.round(r.pnl))}` : '—'}
                        </TableCell>
                        <TableCell>
                          <Chip label={r.comment} size="small" sx={{
                            bgcolor: r.comment === 'Fully Settled' ? '#10b98122' : r.comment === 'Partially Settled' ? '#f59e0b22' : '#ef444422',
                            color: r.comment === 'Fully Settled' ? '#10b981' : r.comment === 'Partially Settled' ? '#f59e0b' : '#ef4444',
                            fontSize: 10, fontWeight: 600
                          }} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                {(data.settlement_history ?? []).length === 0 && (
                  <Typography color="text.secondary" variant="body2" sx={{ textAlign: 'center', py: 2 }}>No settlement history</Typography>
                )}
              </Box>
            )}

            {rightTab === 1 && (
              <Box sx={{ overflowY: 'auto', pr: 0.5, flex: 1, maxHeight: 600 }}>
                {mfFunds.length > 0 ? (
                  <Box>
                    {/* List of Mutual Funds holding this stock */}
                    <Box sx={{ mb: 2.5 }}>
                      <Typography
                        variant="caption"
                        sx={{
                          color: '#94a3b8',
                          fontWeight: 700,
                          textTransform: 'uppercase',
                          letterSpacing: 0.7,
                          display: 'block',
                          mb: 1,
                        }}
                      >
                        Mutual Funds Holding {scrip} ({mfFunds.length}) — Click to View
                      </Typography>
                      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
                        {mfFunds.map((f: any) => {
                          const isSelected = activeMfFund?.fund_code === f.fund_code;
                          const officialName = FUND_CODE_TO_OFFICIAL_NAME[f.fund_code] || f.fund_name;
                          return (
                            <Box
                              key={f.fund_code}
                              onClick={() => setSelectedMfCode(f.fund_code)}
                              sx={{
                                cursor: 'pointer',
                                px: 1.5,
                                py: 0.85,
                                borderRadius: 1.5,
                                border: isSelected
                                  ? '1.5px solid #3b82f6'
                                  : '1px solid #2a2e43',
                                bgcolor: isSelected
                                  ? 'rgba(59,130,246,0.16)'
                                  : 'rgba(15,23,42,0.55)',
                                transition: 'all 0.15s ease',
                                display: 'flex',
                                alignItems: 'center',
                                gap: 1,
                                '&:hover': {
                                  borderColor: '#3b82f6',
                                  bgcolor: isSelected
                                    ? 'rgba(59,130,246,0.22)'
                                    : 'rgba(59,130,246,0.08)',
                                },
                              }}
                            >
                              <Chip
                                label={f.mf_category || 'Fund'}
                                size="small"
                                sx={{
                                  height: 18,
                                  fontSize: 9.5,
                                  fontWeight: 700,
                                  bgcolor:
                                    f.mf_category === 'Flexicap'
                                      ? 'rgba(56,189,248,0.15)'
                                      : 'rgba(167,139,250,0.15)',
                                  color:
                                    f.mf_category === 'Flexicap' ? '#38bdf8' : '#c084fc',
                                }}
                              />
                              <Typography
                                sx={{
                                  fontSize: 12.5,
                                  fontWeight: isSelected ? 700 : 600,
                                  color: isSelected ? '#f8fafc' : '#cbd5e1',
                                }}
                              >
                                {officialName}
                              </Typography>
                              <Typography
                                sx={{
                                  fontSize: 11.5,
                                  fontWeight: 700,
                                  color: isSelected ? '#60a5fa' : '#94a3b8',
                                }}
                              >
                                ₹{Math.round(Number(f.latest_value || 0))} Cr
                              </Typography>
                            </Box>
                          );
                        })}
                      </Box>
                    </Box>

                    {/* Chart 1: Month-Wise Holding Value (₹ Crore) */}
                    <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1, fontSize: 14.5 }}>
                      Month-Wise Holding Value (₹ Crore)
                    </Typography>
                    <ResponsiveContainer width="100%" height={205}>
                      <BarChart data={mfHoldingChartData} margin={{ top: 24, right: 12, left: 0, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                        <XAxis dataKey="month" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                        <YAxis
                          tick={{ fill: '#94a3b8', fontSize: 10 }}
                          domain={[0, (dataMax: number) => (dataMax > 0 ? Math.ceil(dataMax * 1.18) : 10)]}
                        />
                        <RechartsTooltip
                          formatter={(v: any) => [`₹${Number(v).toFixed(2)} Cr`, 'Holding Value']}
                          contentStyle={{ background: '#161824', border: '1px solid #2a2e43', borderRadius: 8 }}
                          labelStyle={{ color: '#f8fafc', fontWeight: 700 }}
                          itemStyle={{ color: '#f8fafc' }}
                        />
                        <Bar dataKey="value" fill="#3b66f5" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                          <LabelList
                            dataKey="value"
                            position="top"
                            formatter={(v: any) => {
                              const num = Number(v || 0);
                              if (num <= 0) return '';
                              return num >= 10 ? Math.round(num) : num.toFixed(1);
                            }}
                            style={{ fill: '#f8fafc', fontSize: 12, fontWeight: 700 }}
                          />
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>

                    <Box sx={{ mb: 2.5 }} />

                    {/* Chart 2: Month-on-Month Holding Change (₹ Crore) */}
                    <Typography variant="subtitle1" sx={{ fontWeight: 700, mb: 1, fontSize: 14.5 }}>
                      Month-on-Month Holding Change (₹ Crore)
                    </Typography>
                    <ResponsiveContainer width="100%" height={240}>
                      <BarChart data={mfChangeChartData} margin={{ top: 34, right: 12, left: 0, bottom: 26 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                        <XAxis dataKey="month" tick={{ fill: '#94a3b8', fontSize: 10 }} />
                        <YAxis
                          tick={{ fill: '#94a3b8', fontSize: 10 }}
                          domain={[
                            (dataMin: number) => (dataMin < 0 ? Math.floor(dataMin * 1.38) : -5),
                            (dataMax: number) => (dataMax > 0 ? Math.ceil(dataMax * 1.38) : 5),
                          ]}
                        />
                        <ReferenceLine y={0} stroke="#64748b" strokeWidth={1} strokeDasharray="3 3" />
                        <RechartsTooltip
                          formatter={(v: any, _name: any, item: any) => {
                            const num = Number(v);
                            const pct = item?.payload?.pct;
                            const pctStr = pct != null ? ` (${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%)` : '';
                            return [`${num >= 0 ? '+' : ''}₹${num.toFixed(2)} Cr${pctStr}`, 'MoM Change'];
                          }}
                          contentStyle={{ background: '#161824', border: '1px solid #2a2e43', borderRadius: 8 }}
                          labelStyle={{ color: '#f8fafc', fontWeight: 700 }}
                          itemStyle={{ color: '#f8fafc' }}
                        />
                        <Bar
                          dataKey="change"
                          fill="#f8fafc"
                          isAnimationActive={false}
                          shape={(props: any) => {
                            const { x, y, width, height, payload } = props;
                            const val = payload?.change ?? 0;
                            const pct = payload?.pct;
                            if (val === 0 && Math.abs(height) < 1) {
                              return (
                                <rect
                                  x={x + width * 0.2}
                                  y={y - 1}
                                  width={width * 0.6}
                                  height={2}
                                  fill="#64748b"
                                  rx={1}
                                />
                              );
                            }
                            const barY = height < 0 ? y + height : y;
                            const barHeight = Math.max(2, Math.abs(height));
                            const color = val > 0 ? '#10b981' : val < 0 ? '#ef4444' : '#64748b';
                            const centerX = x + width / 2;
                            const numStr = `${val > 0 ? '+' : ''}${Math.abs(val) >= 10 ? Math.round(val) : val.toFixed(1)}`;
                            const pctStr =
                              pct != null
                                ? `(${pct > 0 ? '+' : ''}${Math.abs(pct) >= 10 ? Math.round(pct) : pct.toFixed(1)}%)`
                                : '';
                            const numLabelY = val >= 0 ? barY - 17 : barY + barHeight + 13;
                            const pctLabelY = val >= 0 ? barY - 4 : barY + barHeight + 26;

                            return (
                              <g>
                                <rect
                                  x={x}
                                  y={barY}
                                  width={width}
                                  height={barHeight}
                                  fill={color}
                                  rx={2}
                                />
                                <text
                                  x={centerX}
                                  y={numLabelY}
                                  textAnchor="middle"
                                  fill={color}
                                  fontSize={12.5}
                                  fontWeight={700}
                                >
                                  {numStr}
                                </text>
                                {pctStr && (
                                  <text
                                    x={centerX}
                                    y={pctLabelY}
                                    textAnchor="middle"
                                    fill="#cbd5e1"
                                    fontSize={11}
                                    fontWeight={600}
                                  >
                                    {pctStr}
                                  </text>
                                )}
                              </g>
                            );
                          }}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </Box>
                ) : (
                  <Typography color="text.secondary" variant="body2" sx={{ textAlign: 'center', py: 6 }}>
                    This stock is not currently held by any tracked Mutual Funds.
                  </Typography>
                )}
              </Box>
            )}
          </CardContent>
        </Card>
      </Box>

      {/* ════════════════════════════════════════════════════════════════════════
          Target Create / Edit Dialog
          Identical fields to TargetSetting.tsx; stock name pre-filled & locked.
      ════════════════════════════════════════════════════════════════════════ */}
      <Dialog
        open={targetDialogOpen}
        onClose={closeTargetDialog}
        maxWidth="sm"
        fullWidth
        slotProps={{ paper: { sx: { background: '#161824', border: '1px solid #2a2e43', borderRadius: 3 } } }}
      >
        <DialogTitle sx={{ fontWeight: 600 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <TrackChangesIcon sx={{ color: '#2962ff' }} />
            {editTarget ? 'Edit Target' : 'Add New Target'}
          </Box>
        </DialogTitle>

        <DialogContent>
          {/* Stock Name — pre-filled, read-only */}
          <TextField
            label="Stock Name"
            size="small"
            fullWidth
            value={scrip}
            disabled
            sx={{ mt: 1.5, mb: 2 }}
          />

          <Box sx={{ display: 'flex', gap: 2, mb: 2 }}>
            {/* Type */}
            <FormControl size="small" sx={{ flex: 1 }}>
              <InputLabel>Type</InputLabel>
              <Select
                value={targetForm.type}
                label="Type"
                onChange={(e) => setTargetForm({ ...targetForm, type: e.target.value })}
              >
                <MenuItem value="Buy">Buy</MenuItem>
                <MenuItem value="Sell">Sell</MenuItem>
              </Select>
            </FormControl>

            {/* Target Price */}
            <TextField
              label="Target Price"
              type="number"
              size="small"
              value={targetForm.target_price}
              onChange={(e) => setTargetForm({ ...targetForm, target_price: e.target.value })}
              sx={{ flex: 1 }}
            />
          </Box>

          {/* Category */}
          <FormControl size="small" fullWidth sx={{ mb: 2 }}>
            <InputLabel>Category</InputLabel>
            <Select
              value={targetForm.category}
              label="Category"
              onChange={(e) => {
                if (e.target.value === '__add_new__') {
                  setCategoryDialogOpen(true);
                } else {
                  setTargetForm({ ...targetForm, category: e.target.value });
                }
              }}
            >
              {categories.map(cat => (
                <MenuItem key={cat} value={cat}>{cat}</MenuItem>
              ))}
              <MenuItem value="__add_new__" sx={{ color: '#2962ff', fontWeight: 600, borderTop: '1px solid #2a2e43' }}>
                <AddIcon sx={{ fontSize: 16, mr: 0.5 }} /> Add New Category
              </MenuItem>
            </Select>
          </FormControl>

          {/* Comment */}
          <TextField
            fullWidth
            multiline
            rows={3}
            size="small"
            label="Comments"
            value={targetForm.comment}
            onChange={(e) => setTargetForm({ ...targetForm, comment: e.target.value })}
            sx={{ mb: 2 }}
          />

          {/* Bookmark color picker & Triggered checkbox */}
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 2 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Typography variant="body2" sx={{ fontSize: 13, mr: 1 }}>Bookmark:</Typography>
              {BOOKMARK_COLORS.map(b => (
                <Tooltip key={b.key} title={b.label}>
                  <IconButton
                    size="small"
                    onClick={() => setTargetForm({ ...targetForm, bookmark: targetForm.bookmark === b.key ? '' : b.key })}
                    sx={{
                      color: targetForm.bookmark === b.key ? b.color : 'rgba(255,255,255,0.2)',
                      border: targetForm.bookmark === b.key ? `2px solid ${b.color}` : '2px solid transparent',
                      borderRadius: 1,
                      transition: 'all 0.2s',
                      '&:hover': { color: b.color }
                    }}
                  >
                    <FlagIcon sx={{ fontSize: 20 }} />
                  </IconButton>
                </Tooltip>
              ))}
            </Box>

            {editTarget && (
              <FormControlLabel
                control={
                  <Checkbox
                    size="small"
                    checked={Boolean(targetForm.triggered)}
                    onChange={(e) => setTargetForm({ ...targetForm, triggered: e.target.checked })}
                    sx={{
                      color: '#64748b',
                      '&.Mui-checked': { color: '#10b981' }
                    }}
                  />
                }
                label={
                  <Typography
                    variant="body2"
                    sx={{
                      fontSize: 13,
                      fontWeight: 700,
                      color: targetForm.triggered ? '#10b981' : '#94a3b8'
                    }}
                  >
                    Triggered
                  </Typography>
                }
                sx={{ mr: 0 }}
              />
            )}
          </Box>
        </DialogContent>

        <DialogActions sx={{ p: 2, pt: 0 }}>
          <Button onClick={closeTargetDialog} sx={{ textTransform: 'none' }}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleAddOrSaveTarget}
            disabled={!targetForm.target_price}
            sx={{ textTransform: 'none', borderRadius: 2 }}
          >
            {editTarget ? 'Save Changes' : 'Add Target'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Add Category sub-dialog */}
      <Dialog
        open={categoryDialogOpen}
        onClose={() => setCategoryDialogOpen(false)}
        maxWidth="xs"
        fullWidth
        slotProps={{ paper: { sx: { background: '#161824', border: '1px solid #2a2e43', borderRadius: 3 } } }}
      >
        <DialogTitle sx={{ fontWeight: 600 }}>Add New Category</DialogTitle>
        <DialogContent>
          <TextField
            autoFocus
            fullWidth
            size="small"
            label="Category Name"
            value={newCategoryName}
            onChange={(e) => setNewCategoryName(e.target.value)}
            sx={{ mt: 1.5 }}
            onKeyDown={(e) => { if (e.key === 'Enter') handleAddCategory(); }}
          />
        </DialogContent>
        <DialogActions sx={{ p: 2, pt: 0 }}>
          <Button onClick={() => setCategoryDialogOpen(false)} sx={{ textTransform: 'none' }}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleAddCategory}
            disabled={!newCategoryName.trim()}
            sx={{ textTransform: 'none', borderRadius: 2 }}
          >
            Add
          </Button>
        </DialogActions>
      </Dialog>
      {/* ════════════════════════════════════════════════════════════════════════
          PDF Viewer Modal — inline iframe preview of stored research PDFs
      ════════════════════════════════════════════════════════════════════════ */}
      {pdfViewerOpen && (
        <Box
          sx={{
            position: 'fixed',
            inset: 0,
            zIndex: 1400,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            bgcolor: 'rgba(8, 9, 16, 0.75)',
            backdropFilter: 'blur(4px)',
          }}
          onClick={handleClosePdfViewer}
        >
          {/* Floating A4-Sized Container */}
          <Box
            sx={{
              position: 'relative',
              width: '100%',
              maxWidth: '794px', // standard A4 width
              height: '90vh',
              maxHeight: '1123px', // standard A4 aspect height limits
              bgcolor: '#161824',
              border: '1px solid #2a2e43',
              borderRadius: 3,
              boxShadow: '0px 10px 30px rgba(0,0,0,0.5)',
              display: 'flex',
              flexDirection: 'column',
              overflow: 'hidden',
            }}
            onClick={(e) => e.stopPropagation()} // prevent click propagation from closing the modal
          >
            {/* Modal Header */}
            <Box
              sx={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                px: 3,
                py: 1.5,
                bgcolor: '#161824',
                borderBottom: '1px solid #2a2e43',
                flexShrink: 0,
              }}
            >
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                <PictureAsPdfIcon sx={{ color: '#ef4444', fontSize: 22 }} />
                <Typography sx={{ fontWeight: 700, fontSize: 15, color: '#f8fafc' }}>
                  {pdfViewerFilename}
                </Typography>
                <Typography variant="caption" sx={{ color: '#64748b', fontSize: 11 }}>
                  {scrip}
                </Typography>
              </Box>
              <Tooltip title="Close PDF viewer">
                <IconButton
                  id="close-pdf-viewer-btn"
                  onClick={handleClosePdfViewer}
                  sx={{
                    color: '#94a3b8',
                    '&:hover': { color: '#f8fafc', bgcolor: 'rgba(239,68,68,0.12)' },
                    border: '1px solid #2a2e43',
                    borderRadius: 1.5,
                    p: 0.7,
                  }}
                >
                  <CloseIcon sx={{ fontSize: 20 }} />
                </IconButton>
              </Tooltip>
            </Box>

            {/* PDF iframe - serves locally via mounted FastAPI static folder */}
            <Box sx={{ flex: 1, overflow: 'hidden', p: 1, bgcolor: '#1e222d' }}>
              <iframe
                src={pdfViewerUrl}
                width="100%"
                height="100%"
                style={{
                  border: 'none',
                  borderRadius: 6,
                  background: '#fff',
                }}
                title={pdfViewerFilename}
              />
            </Box>
          </Box>
        </Box>
      )}

      {/* Screener.in Quick-View Snapshot Modal */}
      <Dialog
        open={screenerModalOpen}
        onClose={() => setScreenerModalOpen(false)}
        maxWidth="xl"
        fullWidth
        slotProps={{
          paper: {
            sx: {
              bgcolor: '#0f172a',
              border: '1px solid #2a2e43',
              borderRadius: 2,
              backgroundImage: 'none'
            }
          }
        }}
      >
        <DialogTitle
          sx={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 1.5,
            borderBottom: '1px solid #2a2e43',
            py: 1.5,
            px: 2.5
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
            <Typography variant="h6" sx={{ fontWeight: 800, color: '#f8fafc' }}>
              Screener.in Valuation — {screenerData?.symbol || ''}
            </Typography>
            {screenerData?.captured_at && (
              <Chip
                label={`Snapshot: ${screenerData.captured_at} (${screenerData.age_days ?? 0}d old • Auto-cached 90d)`}
                size="small"
                sx={{
                  bgcolor: 'rgba(16,185,129,0.14)',
                  color: '#34d399',
                  fontWeight: 600,
                  fontSize: 11
                }}
              />
            )}
          </Box>

          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            {screenerData?.symbol && (
              <>
                <Tooltip title="Re-capture fresh screenshots from Screener.in now" arrow>
                  <span>
                    <Button
                      variant="outlined"
                      size="small"
                      startIcon={screenerLoading ? <CircularProgress size={14} color="inherit" /> : <RefreshIcon />}
                      onClick={() => handleOpenScreenerSnapshot(screenerData.symbol, true)}
                      disabled={screenerLoading}
                      sx={{
                        textTransform: 'none',
                        fontWeight: 600,
                        borderRadius: 1.5,
                        borderColor: 'rgba(56,189,248,0.4)',
                        color: '#38bdf8'
                      }}
                    >
                      Refresh Snapshot
                    </Button>
                  </span>
                </Tooltip>
                <Button
                  variant="contained"
                  size="small"
                  endIcon={<OpenInNewIcon sx={{ fontSize: 15 }} />}
                  onClick={() => handleOpenScreenerWeb(screenerData.symbol)}
                  sx={{
                    textTransform: 'none',
                    fontWeight: 700,
                    borderRadius: 1.5,
                    bgcolor: '#2962ff',
                    '&:hover': { bgcolor: '#1e4bd8' }
                  }}
                >
                  Open on Screener.in
                </Button>
              </>
            )}
            <IconButton onClick={() => setScreenerModalOpen(false)} size="small" sx={{ color: 'text.secondary' }}>
              <CloseIcon />
            </IconButton>
          </Box>
        </DialogTitle>

        <DialogContent sx={{ p: 2.5 }}>
          {screenerLoading ? (
            <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', py: 8, gap: 2 }}>
              <CircularProgress size={38} />
              <Typography variant="body2" color="text.secondary">
                Capturing Quarterly EPS / PE Ratio Chart & Peer Comparison from Screener.in for{' '}
                <strong>{screenerData?.symbol}</strong>...
              </Typography>
              <Typography variant="caption" color="text.secondary">
                Once saved, this snapshot will load instantly for the next 90 days.
              </Typography>
            </Box>
          ) : screenerError ? (
            <Box sx={{ py: 6, textAlign: 'center' }}>
              <Typography variant="body1" sx={{ color: '#ef4444', fontWeight: 600, mb: 1 }}>
                {screenerError}
              </Typography>
              {screenerData?.symbol && (
                <Button
                  variant="outlined"
                  size="small"
                  endIcon={<OpenInNewIcon />}
                  onClick={() => handleOpenScreenerWeb(screenerData.symbol)}
                  sx={{ mt: 1, textTransform: 'none' }}
                >
                  Open {screenerData.symbol} directly on Screener.in
                </Button>
              )}
            </Box>
          ) : (
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
              {screenerData?.chart_url && (
                <Box>
                  <Typography
                    variant="subtitle2"
                    sx={{ fontWeight: 700, color: '#93c5fd', mb: 1, textTransform: 'uppercase', letterSpacing: 0.6 }}
                  >
                    1. Quarterly TTM EPS Trend & P/E Ratio (3Yr)
                  </Typography>
                  <Box
                    sx={{
                      border: '1px solid #2a2e43',
                      borderRadius: 2,
                      overflow: 'hidden',
                      bgcolor: '#ffffff',
                      p: 1
                    }}
                  >
                    <img
                      src={screenerData.chart_url}
                      alt={`${screenerData.symbol} PE & EPS Chart`}
                      style={{ width: '100%', height: 'auto', display: 'block', borderRadius: 4 }}
                    />
                  </Box>
                </Box>
              )}

              {screenerData?.peers_url && (
                <Box>
                  <Typography
                    variant="subtitle2"
                    sx={{ fontWeight: 700, color: '#93c5fd', mb: 1, textTransform: 'uppercase', letterSpacing: 0.6 }}
                  >
                    2. Peer Comparison
                  </Typography>
                  <Box
                    sx={{
                      border: '1px solid #2a2e43',
                      borderRadius: 2,
                      overflow: 'hidden',
                      bgcolor: '#ffffff',
                      p: 1
                    }}
                  >
                    <img
                      src={screenerData.peers_url}
                      alt={`${screenerData.symbol} Peer Comparison`}
                      style={{ width: '100%', height: 'auto', display: 'block', borderRadius: 4 }}
                    />
                  </Box>
                </Box>
              )}
            </Box>
          )}
        </DialogContent>
      </Dialog>
    </Box>
  );
};

export default StockSummary;
