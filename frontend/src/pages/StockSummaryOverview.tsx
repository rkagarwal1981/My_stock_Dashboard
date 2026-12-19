import React, { useState, useEffect, useMemo, useCallback } from 'react';
import axios from 'axios';
import { AgGridReact } from 'ag-grid-react';
import 'ag-grid-community/styles/ag-grid.css';
import 'ag-grid-community/styles/ag-theme-alpine.css';
import {
  Box,
  Typography,
  Card,
  CardContent,
  Grid,
  Chip,
  Button,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  TextField,
  CircularProgress,
  Tooltip as MuiTooltip,
  InputAdornment,
  IconButton,
  Tabs,
  Tab,
  Collapse,
} from '@mui/material';
import SearchIcon from '@mui/icons-material/Search';
import DownloadIcon from '@mui/icons-material/Download';
import RefreshIcon from '@mui/icons-material/Refresh';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import SwapHorizIcon from '@mui/icons-material/SwapHoriz';
import InsightsIcon from '@mui/icons-material/Insights';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ClearIcon from '@mui/icons-material/Clear';
import EmojiEventsIcon from '@mui/icons-material/EmojiEvents';
import BoltIcon from '@mui/icons-material/Bolt';
import WarningAmberIcon from '@mui/icons-material/WarningAmber';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip as RechartsTooltip,
  Cell,
  Legend,
  LabelList,
} from 'recharts';

interface StockSummaryOverviewProps {
  onViewStock: (scrip: string) => void;
}

interface StockRow {
  script: string;
  display_name: string;
  status: 'Active' | 'Inactive';
  brokers: string[];
  current_qty: number;
  current_value: number;
  invested_value: number;
  buy_txn_count: number;
  sell_txn_count: number;
  total_txn_count: number;
  raw_txn_count: number;
  buy_value: number;
  sell_value: number;
  realized_pnl: number;
  settled_buy_cost: number;
  return_pct: number | null;
  settled_cycles: number;
  win_cycles: number;
  win_rate_pct: number | null;
  avg_holding_days: number | null;
  unrealized_pnl: number;
  unrealized_pnl_pct: number | null;
  total_pnl: number;
  first_trade_date: string | null;
  last_trade_date: string | null;
  isTotalRow?: boolean;
}

type DatePreset = 'all' | 'fy2627' | 'fy2526' | 'ytd2026' | '90d' | '30d' | 'custom';
type TxnBucketKey = 'gt50' | '26_50' | '15_25' | '10_14' | '5_9' | 'lt5';

const TXN_BUCKETS: {
  key: TxnBucketKey;
  label: string;
  fullLabel: string;
  color: string;
  match: (n: number) => boolean;
}[] = [
  { key: 'gt50', label: '> 50', fullLabel: '> 50 Txns', color: '#10b981', match: (n) => n > 50 },
  { key: '26_50', label: '26–50', fullLabel: '26 – 50 Txns', color: '#06b6d4', match: (n) => n > 25 && n <= 50 },
  { key: '15_25', label: '15–25', fullLabel: '15 – 25 Txns', color: '#3b82f6', match: (n) => n >= 15 && n <= 25 },
  { key: '10_14', label: '10–14', fullLabel: '10 – 14 Txns', color: '#8b5cf6', match: (n) => n >= 10 && n <= 14 },
  { key: '5_9', label: '5–9', fullLabel: '5 – 9 Txns', color: '#f59e0b', match: (n) => n >= 5 && n <= 9 },
  { key: 'lt5', label: '< 5', fullLabel: '< 5 Txns', color: '#64748b', match: (n) => n < 5 },
];

const fmtInr = (v: number | null | undefined, signed = false): string => {
  if (v == null || isNaN(Number(v))) return '—';
  const n = Math.round(Number(v));
  if (n === 0) return '₹0';
  const absStr = Math.abs(n).toLocaleString('en-IN');
  if (signed) return `${n > 0 ? '+' : '-'}₹${absStr}`;
  return `${n < 0 ? '-' : ''}₹${absStr}`;
};

const fmtCompact = (v: number): string => {
  const abs = Math.abs(v);
  const sign = v < 0 ? '-' : '';
  if (abs >= 10000000) return `${sign}₹${(abs / 10000000).toFixed(2)}Cr`;
  if (abs >= 100000) return `${sign}₹${(abs / 100000).toFixed(2)}L`;
  if (abs >= 1000) return `${sign}₹${(abs / 1000).toFixed(1)}K`;
  return `${sign}₹${Math.round(abs)}`;
};

const fmtPct = (v: number | null | undefined): string => {
  if (v == null || isNaN(Number(v))) return '—';
  const n = Number(v);
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
};

const isoDaysAgo = (days: number): string => {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
};

const todayIso = (): string => new Date().toISOString().slice(0, 10);

const StockSummaryOverview: React.FC<StockSummaryOverviewProps> = ({ onViewStock }) => {
  const [stocks, setStocks] = useState<StockRow[]>([]);
  const [brokersAvailable, setBrokersAvailable] = useState<string[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [gridApi, setGridApi] = useState<any>(null);

  // Filters
  const [selectedBroker, setSelectedBroker] = useState<string>('All');
  const [datePreset, setDatePreset] = useState<DatePreset>('all');
  const [startDate, setStartDate] = useState<string>('');
  const [endDate, setEndDate] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'Active' | 'Inactive'>('ALL');
  const [selectedBucket, setSelectedBucket] = useState<TxnBucketKey | null>(null);
  const [searchQuery, setSearchQuery] = useState<string>('');

  // Visual Insights controls
  const [showInsights, setShowInsights] = useState<boolean>(true);
  const [chartMode, setChartMode] = useState<'frequency' | 'profit' | 'return' | 'buckets'>('frequency');
  const [leaderTab, setLeaderTab] = useState<0 | 1 | 2>(0);

  const fetchOverview = useCallback(async () => {
    try {
      setLoading(true);
      const params: Record<string, string> = {};
      if (selectedBroker && selectedBroker !== 'All') params.broker = selectedBroker;
      if (startDate) params.start_date = startDate;
      if (endDate) params.end_date = endDate;

      const res = await axios.get('/api/stock-summary-overview', { params });
      setStocks(res.data?.stocks || []);
      if (Array.isArray(res.data?.brokers_available)) {
        setBrokersAvailable(res.data.brokers_available);
      }
    } catch (err) {
      console.error('Failed to load Stock Summary Overview:', err);
    } finally {
      setLoading(false);
    }
  }, [selectedBroker, startDate, endDate]);

  useEffect(() => {
    fetchOverview();
  }, [fetchOverview]);

  const applyDatePreset = (preset: DatePreset) => {
    setDatePreset(preset);
    const today = todayIso();
    switch (preset) {
      case 'all':
        setStartDate('');
        setEndDate('');
        break;
      case 'fy2627':
        setStartDate('2026-04-01');
        setEndDate(today);
        break;
      case 'fy2526':
        setStartDate('2025-04-01');
        setEndDate('2026-03-31');
        break;
      case 'ytd2026':
        setStartDate('2026-01-01');
        setEndDate(today);
        break;
      case '90d':
        setStartDate(isoDaysAgo(90));
        setEndDate(today);
        break;
      case '30d':
        setStartDate(isoDaysAgo(30));
        setEndDate(today);
        break;
      default:
        break;
    }
  };

  // Client-side Status + Search filtering (base set for Txn Buckets chart so all buckets remain clickable)
  const baseFilteredStocks = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return stocks.filter((s) => {
      if (statusFilter !== 'ALL' && s.status !== statusFilter) return false;
      if (q && !s.display_name.toLowerCase().includes(q) && !s.script.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [stocks, statusFilter, searchQuery]);

  // Apply optional Txn Bucket click-filter on top
  const filteredStocks = useMemo(() => {
    if (!selectedBucket) return baseFilteredStocks;
    const bucketDef = TXN_BUCKETS.find((b) => b.key === selectedBucket);
    if (!bucketDef) return baseFilteredStocks;
    return baseFilteredStocks.filter((s) => bucketDef.match(s.total_txn_count || 0));
  }, [baseFilteredStocks, selectedBucket]);

  // Txn Bucket distribution data (Buy + Sell count buckets)
  const txnBucketData = useMemo(() => {
    const totalBase = baseFilteredStocks.length;
    return TXN_BUCKETS.map((b) => {
      const members = baseFilteredStocks.filter((s) => b.match(s.total_txn_count || 0));
      const activeCount = members.filter((s) => s.status === 'Active').length;
      const inactiveCount = members.length - activeCount;
      const buyTxns = members.reduce((acc, s) => acc + (s.buy_txn_count || 0), 0);
      const sellTxns = members.reduce((acc, s) => acc + (s.sell_txn_count || 0), 0);
      const realizedPnl = members.reduce((acc, s) => acc + (s.realized_pnl || 0), 0);
      const settledCost = members.reduce((acc, s) => acc + (s.settled_buy_cost || 0), 0);
      const returnPct = settledCost > 0 ? (realizedPnl / settledCost) * 100 : null;
      const topNames = [...members]
        .sort((a, b2) => b2.total_txn_count - a.total_txn_count)
        .slice(0, 5)
        .map((s) => `${s.display_name} (${s.total_txn_count})`);

      const sharePct = totalBase > 0 ? (members.length / totalBase) * 100 : 0;

      return {
        key: b.key,
        label: b.label,
        fullLabel: b.fullLabel,
        color: b.color,
        stockCount: members.length,
        sharePct,
        barLabel: `${members.length} (${sharePct.toFixed(1)}%)`,
        activeCount,
        inactiveCount,
        totalTxns: buyTxns + sellTxns,
        buyTxns,
        sellTxns,
        realizedPnl,
        returnPct,
        topNames,
      };
    });
  }, [baseFilteredStocks]);

  const activeCountAll = useMemo(() => stocks.filter((s) => s.status === 'Active').length, [stocks]);
  const inactiveCountAll = useMemo(() => stocks.filter((s) => s.status === 'Inactive').length, [stocks]);

  // Dynamic KPIs over filteredStocks
  const kpi = useMemo(() => {
    let active = 0;
    let inactive = 0;
    let buyTxns = 0;
    let sellTxns = 0;
    let currVal = 0;
    let invVal = 0;
    let realPnl = 0;
    let settledCost = 0;
    let unrealPnl = 0;
    let settledStocks = 0;
    let winningStocks = 0;
    let holdSum = 0;
    let holdCnt = 0;

    for (const s of filteredStocks) {
      if (s.status === 'Active') active++;
      else inactive++;
      buyTxns += s.buy_txn_count || 0;
      sellTxns += s.sell_txn_count || 0;
      currVal += s.current_value || 0;
      invVal += s.invested_value || 0;
      realPnl += s.realized_pnl || 0;
      settledCost += s.settled_buy_cost || 0;
      unrealPnl += s.unrealized_pnl || 0;
      if (s.settled_cycles > 0) {
        settledStocks++;
        if (s.realized_pnl > 0) winningStocks++;
      }
      if (s.avg_holding_days != null) {
        holdSum += s.avg_holding_days;
        holdCnt++;
      }
    }

    const totalTxns = buyTxns + sellTxns;
    const retPct = settledCost > 0 ? (realPnl / settledCost) * 100 : 0;
    const unrealPct = invVal > 0 ? (unrealPnl / invVal) * 100 : 0;
    const winRate = settledStocks > 0 ? (winningStocks / settledStocks) * 100 : 0;
    const avgHold = holdCnt > 0 ? holdSum / holdCnt : null;

    return {
      totalStocks: filteredStocks.length,
      active,
      inactive,
      buyTxns,
      sellTxns,
      totalTxns,
      avgTxnsPerStock: filteredStocks.length > 0 ? totalTxns / filteredStocks.length : 0,
      currVal,
      invVal,
      realPnl,
      settledCost,
      retPct,
      unrealPnl,
      unrealPct,
      combinedPnl: realPnl + unrealPnl,
      settledStocks,
      winningStocks,
      winRate,
      avgHold,
    };
  }, [filteredStocks]);

  // Pinned bottom summary row for AG Grid
  const pinnedBottomRowData = useMemo(() => {
    if (filteredStocks.length === 0) return [];
    return [
      {
        isTotalRow: true,
        script: 'TOTAL',
        display_name: `Total (${kpi.totalStocks} stocks)`,
        status: `${kpi.active}A / ${kpi.inactive}I` as any,
        brokers: [],
        current_qty: 0,
        current_value: kpi.currVal,
        invested_value: kpi.invVal,
        buy_txn_count: kpi.buyTxns,
        sell_txn_count: kpi.sellTxns,
        total_txn_count: kpi.totalTxns,
        raw_txn_count: 0,
        buy_value: 0,
        sell_value: 0,
        realized_pnl: kpi.realPnl,
        settled_buy_cost: kpi.settledCost,
        return_pct: kpi.settledCost > 0 ? Number(kpi.retPct.toFixed(2)) : null,
        settled_cycles: 0,
        win_cycles: 0,
        win_rate_pct: null,
        avg_holding_days: kpi.avgHold != null ? Number(kpi.avgHold.toFixed(1)) : null,
        unrealized_pnl: kpi.unrealPnl,
        unrealized_pnl_pct: kpi.invVal > 0 ? Number(kpi.unrealPct.toFixed(2)) : null,
        total_pnl: kpi.combinedPnl,
        first_trade_date: null,
        last_trade_date: null,
      },
    ];
  }, [filteredStocks.length, kpi]);

  // Chart data (Top 12)
  const chartData = useMemo(() => {
    if (chartMode === 'frequency') {
      return [...filteredStocks]
        .filter((s) => s.total_txn_count > 0)
        .sort((a, b) => b.total_txn_count - a.total_txn_count || b.realized_pnl - a.realized_pnl)
        .slice(0, 12);
    }
    if (chartMode === 'profit') {
      return [...filteredStocks]
        .filter((s) => s.realized_pnl !== 0)
        .sort((a, b) => b.realized_pnl - a.realized_pnl)
        .slice(0, 12);
    }
    return [...filteredStocks]
      .filter((s) => s.return_pct != null && s.settled_cycles >= 1)
      .sort((a, b) => (b.return_pct ?? -999) - (a.return_pct ?? -999))
      .slice(0, 12);
  }, [filteredStocks, chartMode]);

  // Leaderboard lists
  const leaderboard = useMemo(() => {
    const topProfit = [...filteredStocks]
      .filter((s) => s.realized_pnl > 0)
      .sort((a, b) => b.realized_pnl - a.realized_pnl)
      .slice(0, 6);

    const bestReturn = [...filteredStocks]
      .filter((s) => s.return_pct != null && s.settled_cycles >= 2)
      .sort((a, b) => (b.return_pct ?? -999) - (a.return_pct ?? -999))
      .slice(0, 6);

    const drags = [...filteredStocks]
      .filter((s) => s.realized_pnl < 0 || (s.total_txn_count >= 6 && (s.return_pct ?? 0) < 1.5))
      .sort((a, b) => a.realized_pnl - b.realized_pnl || b.total_txn_count - a.total_txn_count)
      .slice(0, 6);

    return { topProfit, bestReturn, drags };
  }, [filteredStocks]);

  const handleExportCsv = () => {
    if (!gridApi) return;
    const suffix = `${selectedBroker}_${startDate || 'all'}_${endDate || 'now'}`;
    gridApi.exportDataAsCsv({
      fileName: `Stock_Summary_${suffix}.csv`,
      skipPinnedBottom: false,
    });
  };

  // AG Grid Column Definitions (8 requested columns + Avg Hold & Total P&L)
  const columnDefs = useMemo(
    () => [
      {
        field: 'display_name',
        headerName: 'Stock Name',
        pinned: 'left',
        minWidth: 165,
        flex: 1.4,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          if (!row) return null;
          if (row.isTotalRow) {
            return <span style={{ fontWeight: 800, color: '#f8fafc' }}>{row.display_name}</span>;
          }
          return (
            <MuiTooltip
              title={`Brokers: ${(row.brokers || []).join(', ') || '—'}${row.last_trade_date ? ` • Last Trade: ${row.last_trade_date}` : ''}`}
              arrow
              placement="right"
            >
              <span
                onClick={() => onViewStock(row.script)}
                style={{
                  cursor: 'pointer',
                  color: '#38bdf8',
                  fontWeight: 700,
                  textDecoration: 'none',
                }}
              >
                {row.display_name}
              </span>
            </MuiTooltip>
          );
        },
      },
      {
        field: 'status',
        headerName: 'Status',
        minWidth: 105,
        flex: 0.85,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          if (!row) return null;
          if (row.isTotalRow) {
            return <span style={{ fontWeight: 700, fontSize: 12, color: '#94a3b8' }}>{p.value}</span>;
          }
          const isActive = p.value === 'Active';
          return (
            <Chip
              label={p.value}
              size="small"
              sx={{
                height: 22,
                fontSize: 11,
                fontWeight: 700,
                bgcolor: isActive ? 'rgba(16, 185, 129, 0.16)' : 'rgba(148, 163, 184, 0.14)',
                color: isActive ? '#10b981' : '#94a3b8',
                border: isActive ? '1px solid rgba(16, 185, 129, 0.35)' : '1px solid rgba(148, 163, 184, 0.22)',
              }}
            />
          );
        },
      },
      {
        field: 'current_value',
        headerName: 'Current Value',
        type: 'numericColumn',
        minWidth: 130,
        flex: 1.05,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          if (!row) return null;
          if (!row.isTotalRow && row.status === 'Inactive' && !row.current_value) {
            return <span style={{ color: '#64748b' }}>—</span>;
          }
          return (
            <span style={{ fontWeight: row.isTotalRow ? 800 : 600, color: '#f8fafc' }}>
              {fmtInr(p.value)}
            </span>
          );
        },
      },
      {
        field: 'total_txn_count',
        headerName: '# of Txn (Buy / Sell)',
        type: 'numericColumn',
        minWidth: 165,
        flex: 1.25,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          if (!row) return null;
          const b = row.buy_txn_count || 0;
          const s = row.sell_txn_count || 0;
          const tot = row.total_txn_count || 0;
          const tipText = row.isTotalRow
            ? `${b} Buy sessions • ${s} Sell sessions`
            : `${b} Buy & ${s} Sell days (${row.raw_txn_count} raw fills) | Buy Vol: ${fmtCompact(row.buy_value)} • Sell Vol: ${fmtCompact(row.sell_value)}`;

          return (
            <MuiTooltip title={tipText} arrow>
              <Box sx={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'flex-end', gap: 0.75, width: '100%' }}>
                <span style={{ fontWeight: 800, color: '#f8fafc', fontSize: 13.5 }}>{tot}</span>
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    padding: '1px 6px',
                    borderRadius: 4,
                    background: 'rgba(16, 185, 129, 0.14)',
                    color: '#10b981',
                  }}
                >
                  {b}B
                </span>
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    padding: '1px 6px',
                    borderRadius: 4,
                    background: 'rgba(239, 68, 68, 0.14)',
                    color: '#ef4444',
                  }}
                >
                  {s}S
                </span>
              </Box>
            </MuiTooltip>
          );
        },
      },
      {
        field: 'realized_pnl',
        headerName: 'Realized P&L',
        type: 'numericColumn',
        minWidth: 130,
        flex: 1.05,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          const v = Number(p.value || 0);
          if (!row?.isTotalRow && row?.settled_cycles === 0 && v === 0) {
            return <span style={{ color: '#64748b' }}>—</span>;
          }
          const color = v > 0 ? '#10b981' : v < 0 ? '#ef4444' : '#94a3b8';
          return (
            <span style={{ color, fontWeight: row?.isTotalRow ? 800 : 700 }}>
              {fmtInr(v, true)}
            </span>
          );
        },
      },
      {
        field: 'return_pct',
        headerName: 'Return %age',
        type: 'numericColumn',
        minWidth: 115,
        flex: 0.95,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          if (p.value == null) return <span style={{ color: '#64748b' }}>—</span>;
          const v = Number(p.value);
          const color = v >= 0 ? '#10b981' : '#ef4444';
          return (
            <span style={{ color, fontWeight: row?.isTotalRow ? 800 : 700 }}>
              {fmtPct(v)}
            </span>
          );
        },
      },
      {
        field: 'unrealized_pnl',
        headerName: 'Unrealized P&L',
        type: 'numericColumn',
        minWidth: 135,
        flex: 1.05,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          if (!row?.isTotalRow && row?.status === 'Inactive') {
            return <span style={{ color: '#64748b' }}>—</span>;
          }
          const v = Number(p.value || 0);
          const color = v > 0 ? '#10b981' : v < 0 ? '#ef4444' : '#94a3b8';
          return (
            <span style={{ color, fontWeight: row?.isTotalRow ? 800 : 700 }}>
              {fmtInr(v, true)}
            </span>
          );
        },
      },
      {
        field: 'unrealized_pnl_pct',
        headerName: 'Unrealized P&L %age',
        type: 'numericColumn',
        minWidth: 145,
        flex: 1.05,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          if (p.value == null || (!row?.isTotalRow && row?.status === 'Inactive')) {
            return <span style={{ color: '#64748b' }}>—</span>;
          }
          const v = Number(p.value);
          const color = v >= 0 ? '#10b981' : '#ef4444';
          return (
            <span style={{ color, fontWeight: row?.isTotalRow ? 800 : 700 }}>
              {fmtPct(v)}
            </span>
          );
        },
      },
      {
        field: 'avg_holding_days',
        headerName: 'Avg Hold',
        type: 'numericColumn',
        minWidth: 95,
        flex: 0.75,
        cellRenderer: (p: any) => {
          if (p.value == null) return <span style={{ color: '#64748b' }}>—</span>;
          return <span style={{ color: '#cbd5e1', fontWeight: 600 }}>{Number(p.value).toFixed(0)}d</span>;
        },
      },
      {
        field: 'total_pnl',
        headerName: 'Net P&L',
        type: 'numericColumn',
        minWidth: 125,
        flex: 1,
        cellRenderer: (p: any) => {
          const row: StockRow = p.data;
          const v = Number(p.value || 0);
          const color = v > 0 ? '#10b981' : v < 0 ? '#ef4444' : '#94a3b8';
          return (
            <span style={{ color, fontWeight: row?.isTotalRow ? 800 : 700 }}>
              {fmtInr(v, true)}
            </span>
          );
        },
      },
    ],
    [onViewStock]
  );

  return (
    <Box className="fade-in">
      {/* Header Row */}
      <Box sx={{ mb: 2.5, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 2 }}>
        <Box>
          <Typography variant="h5" sx={{ fontWeight: 700, display: 'flex', alignItems: 'center', gap: 1 }}>
            <SwapHorizIcon color="primary" /> Stock Summary
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Complete trading history across all equity stocks — track Buy/Sell rotation frequency, LIFO realized returns, and live unrealized performance
          </Typography>
        </Box>
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
          <Button
            variant="outlined"
            size="small"
            startIcon={showInsights ? <ExpandLessIcon /> : <ExpandMoreIcon />}
            onClick={() => setShowInsights((v) => !v)}
            sx={{ borderColor: '#2a2e43', color: '#cbd5e1' }}
          >
            {showInsights ? 'Hide Insights' : 'Show Insights'}
          </Button>
          <Button
            variant="outlined"
            size="small"
            startIcon={<DownloadIcon />}
            onClick={handleExportCsv}
            disabled={filteredStocks.length === 0}
          >
            Export CSV
          </Button>
          <IconButton
            onClick={fetchOverview}
            disabled={loading}
            title="Refresh Stock Summary"
            sx={{ color: 'primary.main', border: '1px solid #2a2e43', borderRadius: 1.5 }}
            size="small"
          >
            {loading ? <CircularProgress size={18} /> : <RefreshIcon fontSize="small" />}
          </IconButton>
        </Box>
      </Box>

      {/* Filter Bar Card */}
      <Card sx={{ background: 'rgba(22, 24, 36, 0.85)', border: '1px solid #2a2e43', borderRadius: 2, mb: 2.5 }}>
        <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
          {/* Date Presets + Broker + Date Pickers */}
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5, mb: 1.75 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700, textTransform: 'uppercase', mr: 0.5 }}>
                Date Range:
              </Typography>
              {(
                [
                  { id: 'all', label: 'All Time' },
                  { id: 'fy2627', label: 'FY 26-27' },
                  { id: 'fy2526', label: 'FY 25-26' },
                  { id: 'ytd2026', label: '2026 YTD' },
                  { id: '90d', label: 'Last 90D' },
                  { id: '30d', label: 'Last 30D' },
                ] as { id: DatePreset; label: string }[]
              ).map((p) => (
                <Chip
                  key={p.id}
                  label={p.label}
                  size="small"
                  clickable
                  onClick={() => applyDatePreset(p.id)}
                  sx={{
                    height: 26,
                    fontSize: 12,
                    fontWeight: 700,
                    bgcolor: datePreset === p.id ? '#2962ff' : 'rgba(255,255,255,0.05)',
                    color: datePreset === p.id ? '#fff' : '#cbd5e1',
                    border: datePreset === p.id ? '1px solid #2962ff' : '1px solid #2a2e43',
                  }}
                />
              ))}
            </Box>

            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, flexWrap: 'wrap', ml: 'auto' }}>
              <TextField
                label="From Date"
                type="date"
                size="small"
                value={startDate}
                onChange={(e) => {
                  setDatePreset('custom');
                  setStartDate(e.target.value);
                }}
                slotProps={{ inputLabel: { shrink: true } }}
                sx={{ width: 155 }}
              />
              <TextField
                label="To Date"
                type="date"
                size="small"
                value={endDate}
                onChange={(e) => {
                  setDatePreset('custom');
                  setEndDate(e.target.value);
                }}
                slotProps={{ inputLabel: { shrink: true } }}
                sx={{ width: 155 }}
              />
              <FormControl size="small" sx={{ minWidth: 150 }}>
                <InputLabel id="ss-broker-label">Broker</InputLabel>
                <Select
                  labelId="ss-broker-label"
                  value={selectedBroker}
                  label="Broker"
                  onChange={(e) => setSelectedBroker(e.target.value)}
                >
                  <MenuItem value="All">All Brokers</MenuItem>
                  {brokersAvailable.map((b) => (
                    <MenuItem key={b} value={b}>
                      {b}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Box>
          </Box>

          {/* Status Filter Pills + Search */}
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5, pt: 1.25, borderTop: '1px solid rgba(42, 46, 67, 0.7)' }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Typography variant="caption" color="text.secondary" sx={{ fontWeight: 700, textTransform: 'uppercase', mr: 0.5 }}>
                Status:
              </Typography>
              {(
                [
                  { id: 'ALL', label: `All (${stocks.length})`, color: '#2962ff' },
                  { id: 'Active', label: `Active (${activeCountAll})`, color: '#10b981' },
                  { id: 'Inactive', label: `Inactive (${inactiveCountAll})`, color: '#94a3b8' },
                ] as const
              ).map((st) => {
                const selected = statusFilter === st.id;
                return (
                  <Chip
                    key={st.id}
                    label={st.label}
                    size="small"
                    clickable
                    onClick={() => setStatusFilter(st.id)}
                    sx={{
                      height: 26,
                      fontSize: 12,
                      fontWeight: 700,
                      bgcolor: selected ? `${st.color}28` : 'rgba(255,255,255,0.04)',
                      color: selected ? st.color : '#94a3b8',
                      border: selected ? `1px solid ${st.color}` : '1px solid #2a2e43',
                    }}
                  />
                );
              })}
              {selectedBucket && (() => {
                const activeB = txnBucketData.find((b) => b.key === selectedBucket);
                return activeB ? (
                  <Chip
                    label={`Txn Bucket: ${activeB.label} (${activeB.stockCount})`}
                    size="small"
                    onDelete={() => setSelectedBucket(null)}
                    sx={{
                      height: 26,
                      fontSize: 12,
                      fontWeight: 700,
                      bgcolor: `${activeB.color}28`,
                      color: activeB.color,
                      border: `1px solid ${activeB.color}`,
                      '& .MuiChip-deleteIcon': { color: activeB.color },
                    }}
                  />
                ) : null;
              })()}
            </Box>

            <TextField
              size="small"
              placeholder="Search stock name..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              sx={{ width: { xs: '100%', sm: 260 } }}
              slotProps={{
                input: {
                  startAdornment: (
                    <InputAdornment position="start">
                      <SearchIcon sx={{ fontSize: 18, color: '#94a3b8' }} />
                    </InputAdornment>
                  ),
                  endAdornment: searchQuery ? (
                    <InputAdornment position="end">
                      <IconButton size="small" onClick={() => setSearchQuery('')}>
                        <ClearIcon sx={{ fontSize: 16 }} />
                      </IconButton>
                    </InputAdornment>
                  ) : null,
                },
              }}
            />
          </Box>
        </CardContent>
      </Card>

      {/* 5-Card KPI Strip */}
      <Grid container spacing={2} sx={{ mb: 2.5 }}>
        {[
          {
            label: 'Stocks Traded',
            value: String(kpi.totalStocks),
            sub: `${kpi.active} Active • ${kpi.inactive} Inactive`,
            color: '#38bdf8',
          },
          {
            label: 'Total Transactions',
            value: kpi.totalTxns.toLocaleString('en-IN'),
            sub: `${kpi.buyTxns} Buys • ${kpi.sellTxns} Sells (${kpi.avgTxnsPerStock.toFixed(1)}/stock)`,
            color: '#a78bfa',
          },
          {
            label: 'Realized P&L (LIFO)',
            value: fmtInr(kpi.realPnl, true),
            sub: `Return: ${fmtPct(kpi.retPct)} • Win Rate: ${kpi.winRate.toFixed(0)}%`,
            color: kpi.realPnl >= 0 ? '#10b981' : '#ef4444',
          },
          {
            label: 'Unrealized P&L (LIFO)',
            value: fmtInr(kpi.unrealPnl, true),
            sub: `${fmtPct(kpi.unrealPct)} on ${fmtCompact(kpi.currVal)} value`,
            color: kpi.unrealPnl >= 0 ? '#10b981' : '#ef4444',
          },
          {
            label: 'Combined Net P&L',
            value: fmtInr(kpi.combinedPnl, true),
            sub: kpi.avgHold != null ? `Avg Hold: ${kpi.avgHold.toFixed(1)}d across settled` : 'Realized + Unrealized',
            color: kpi.combinedPnl >= 0 ? '#10b981' : '#ef4444',
          },
        ].map((card) => (
          <Grid size={{ xs: 12, sm: 6, lg: 2.4 }} key={card.label}>
            <Card
              sx={{
                background: 'rgba(22, 24, 36, 0.78)',
                border: '1px solid #2a2e43',
                borderRadius: 2,
                height: '100%',
              }}
            >
              <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
                <Typography
                  variant="caption"
                  color="text.secondary"
                  sx={{ fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.7, fontSize: 11 }}
                >
                  {card.label}
                </Typography>
                <Typography variant="h5" sx={{ fontWeight: 800, color: card.color, mt: 0.4 }}>
                  {card.value}
                </Typography>
                <Typography variant="caption" sx={{ color: '#94a3b8', display: 'block', mt: 0.35, fontSize: 11.5 }}>
                  {card.sub}
                </Typography>
              </CardContent>
            </Card>
          </Grid>
        ))}
      </Grid>

      {/* Creative Visual Insights Panel (Collapsible) */}
      <Collapse in={showInsights && baseFilteredStocks.length > 0}>
        <Grid container spacing={2} sx={{ mb: 2.5 }}>
          {/* Left: Top 12 Chart / Txn Buckets */}
          <Grid size={{ xs: 12, lg: 7 }}>
            <Card sx={{ background: 'rgba(22, 24, 36, 0.78)', border: '1px solid #2a2e43', borderRadius: 2, height: '100%' }}>
              <CardContent sx={{ p: 2.25 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1, mb: 1.5 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                    <InsightsIcon sx={{ color: '#38bdf8', fontSize: 20 }} />
                    <Box>
                      <Typography variant="subtitle1" sx={{ fontWeight: 700, lineHeight: 1.25 }}>
                        {chartMode === 'frequency'
                          ? 'Top 12 Most Actively Rotated Stocks (Buy vs Sell Txns)'
                          : chartMode === 'profit'
                            ? 'Top 12 Realized Profit Generators'
                            : chartMode === 'return'
                              ? 'Top 12 Highest Realized Return %age Stocks'
                              : 'Stock Count by # of Txns Bucket (Buy + Sell)'}
                      </Typography>
                      {chartMode === 'buckets' && (
                        <Typography variant="caption" color="text.secondary" sx={{ fontSize: 11 }}>
                          Click any bucket bar to filter the table below
                        </Typography>
                      )}
                    </Box>
                  </Box>
                  <Box sx={{ display: 'flex', gap: 0.75, flexWrap: 'wrap' }}>
                    {(
                      [
                        { id: 'frequency', label: 'Most Traded' },
                        { id: 'profit', label: 'Top Profit' },
                        { id: 'return', label: 'Top Return %' },
                        { id: 'buckets', label: 'Txn Buckets' },
                      ] as const
                    ).map((m) => (
                      <Chip
                        key={m.id}
                        label={m.label}
                        size="small"
                        clickable
                        onClick={() => setChartMode(m.id)}
                        sx={{
                          height: 24,
                          fontSize: 11.5,
                          fontWeight: 700,
                          bgcolor: chartMode === m.id ? '#2962ff' : 'rgba(255,255,255,0.05)',
                          color: chartMode === m.id ? '#fff' : '#94a3b8',
                        }}
                      />
                    ))}
                  </Box>
                </Box>

                <Box sx={{ height: 270, width: '100%' }}>
                  {chartMode === 'buckets' ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={txnBucketData}
                        margin={{ top: 24, right: 16, left: 4, bottom: 10 }}
                        onClick={(state: any) => {
                          const clickedKey = state?.activePayload?.[0]?.payload?.key as TxnBucketKey | undefined;
                          if (clickedKey) {
                            setSelectedBucket((prev) => (prev === clickedKey ? null : clickedKey));
                          }
                        }}
                        style={{ cursor: 'pointer' }}
                      >
                        <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" vertical={false} />
                        <XAxis
                          dataKey="label"
                          tick={{ fill: '#cbd5e1', fontSize: 12, fontWeight: 600 }}
                          tickLine={false}
                        />
                        <YAxis
                          tick={{ fill: '#94a3b8', fontSize: 11 }}
                          allowDecimals={false}
                          label={{
                            value: '# of Stocks',
                            angle: -90,
                            position: 'insideLeft',
                            style: { fill: '#94a3b8', fontSize: 11 },
                          }}
                        />
                        <RechartsTooltip
                          cursor={{ fill: 'rgba(255,255,255,0.04)' }}
                          content={({ active, payload }) => {
                            if (!active || !payload || !payload.length) return null;
                            const b = payload[0].payload;
                            return (
                              <Box
                                sx={{
                                  bgcolor: '#161824',
                                  border: '1px solid #2a2e43',
                                  borderRadius: 1.5,
                                  px: 1.75,
                                  py: 1.25,
                                  maxWidth: 290,
                                  boxShadow: '0 8px 24px rgba(0,0,0,0.55)',
                                }}
                              >
                                <Typography sx={{ fontWeight: 800, color: b.color, fontSize: 13.5, mb: 0.4 }}>
                                  {b.fullLabel}
                                </Typography>
                                <Typography sx={{ fontSize: 12.5, color: '#f8fafc', fontWeight: 700 }}>
                                  Stocks: {b.stockCount}{' '}
                                  <span style={{ color: '#94a3b8', fontWeight: 500 }}>
                                    ({b.sharePct.toFixed(1)}% of total)
                                  </span>
                                </Typography>
                                <Typography sx={{ fontSize: 12, color: '#cbd5e1', mt: 0.2 }}>
                                  <span style={{ color: '#10b981' }}>{b.activeCount} Active</span> •{' '}
                                  <span style={{ color: '#94a3b8' }}>{b.inactiveCount} Inactive</span>
                                </Typography>
                                <Typography sx={{ fontSize: 12, color: '#cbd5e1', mt: 0.2 }}>
                                  Total Txns: <strong>{b.totalTxns.toLocaleString('en-IN')}</strong> ({b.buyTxns}B / {b.sellTxns}S)
                                </Typography>
                                <Typography
                                  sx={{
                                    fontSize: 12.5,
                                    fontWeight: 700,
                                    color: b.realizedPnl >= 0 ? '#10b981' : '#ef4444',
                                    mt: 0.3,
                                  }}
                                >
                                  Realized P&amp;L: {fmtInr(b.realizedPnl, true)} ({fmtPct(b.returnPct)})
                                </Typography>
                                {b.topNames.length > 0 && (
                                  <Typography sx={{ fontSize: 11, color: '#94a3b8', mt: 0.5, pt: 0.5, borderTop: '1px solid #2a2e43' }}>
                                    Top: {b.topNames.join(', ')}
                                    {b.stockCount > b.topNames.length ? ` +${b.stockCount - b.topNames.length} more` : ''}
                                  </Typography>
                                )}
                              </Box>
                            );
                          }}
                        />
                        <Bar
                          dataKey="stockCount"
                          name="# of Stocks"
                          radius={[6, 6, 0, 0]}
                          maxBarSize={56}
                          isAnimationActive={false}
                        >
                          {txnBucketData.map((entry) => {
                            const dimmed = selectedBucket != null && selectedBucket !== entry.key;
                            return (
                              <Cell
                                key={entry.key}
                                fill={entry.color}
                                fillOpacity={dimmed ? 0.3 : 1}
                                stroke={selectedBucket === entry.key ? '#ffffff' : 'none'}
                                strokeWidth={selectedBucket === entry.key ? 2 : 0}
                              />
                            );
                          })}
                          <LabelList
                            dataKey="barLabel"
                            position="top"
                            style={{ fill: '#f8fafc', fontSize: 12.5, fontWeight: 700 }}
                          />
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  ) : chartData.length > 0 ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={chartData} margin={{ top: 10, right: 12, left: 4, bottom: 26 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" vertical={false} />
                        <XAxis
                          dataKey="display_name"
                          tick={{ fill: '#94a3b8', fontSize: 11 }}
                          angle={-25}
                          textAnchor="end"
                          interval={0}
                          height={44}
                        />
                        <YAxis
                          tick={{ fill: '#94a3b8', fontSize: 11 }}
                          tickFormatter={(v) =>
                            chartMode === 'frequency'
                              ? String(v)
                              : chartMode === 'profit'
                                ? fmtCompact(Number(v))
                                : `${Number(v).toFixed(0)}%`
                          }
                        />
                        <RechartsTooltip
                          cursor={{ fill: 'rgba(255,255,255,0.04)' }}
                          content={({ active, payload }) => {
                            if (!active || !payload || !payload.length) return null;
                            const s: StockRow = payload[0].payload;
                            return (
                              <Box
                                sx={{
                                  bgcolor: '#161824',
                                  border: '1px solid #2a2e43',
                                  borderRadius: 1.5,
                                  px: 1.75,
                                  py: 1.25,
                                  boxShadow: '0 8px 24px rgba(0,0,0,0.5)',
                                }}
                              >
                                <Typography sx={{ fontWeight: 800, color: '#f8fafc', fontSize: 13.5, mb: 0.5 }}>
                                  {s.display_name}{' '}
                                  <span style={{ color: s.status === 'Active' ? '#10b981' : '#94a3b8', fontSize: 11 }}>
                                    ({s.status})
                                  </span>
                                </Typography>
                                <Typography sx={{ fontSize: 12.5, color: '#cbd5e1' }}>
                                  Txns: <strong>{s.total_txn_count}</strong>{' '}
                                  (<span style={{ color: '#10b981' }}>{s.buy_txn_count} Buy</span> /{' '}
                                  <span style={{ color: '#ef4444' }}>{s.sell_txn_count} Sell</span>)
                                </Typography>
                                <Typography sx={{ fontSize: 12.5, color: s.realized_pnl >= 0 ? '#10b981' : '#ef4444', fontWeight: 700, mt: 0.25 }}>
                                  Realized P&amp;L: {fmtInr(s.realized_pnl, true)} ({fmtPct(s.return_pct)})
                                </Typography>
                                {s.status === 'Active' && (
                                  <Typography sx={{ fontSize: 12, color: s.unrealized_pnl >= 0 ? '#38bdf8' : '#f87171', mt: 0.2 }}>
                                    Unrealized: {fmtInr(s.unrealized_pnl, true)} ({fmtPct(s.unrealized_pnl_pct)})
                                  </Typography>
                                )}
                                {s.avg_holding_days != null && (
                                  <Typography sx={{ fontSize: 11.5, color: '#94a3b8', mt: 0.2 }}>
                                    Avg Hold: {s.avg_holding_days.toFixed(1)}d • Win Cycles: {s.win_cycles}/{s.settled_cycles}
                                  </Typography>
                                )}
                              </Box>
                            );
                          }}
                        />
                        {chartMode === 'frequency' ? (
                          <>
                            <Legend wrapperStyle={{ fontSize: 12, paddingTop: 2 }} />
                            <Bar dataKey="buy_txn_count" name="Buy Txns" fill="#10b981" radius={[3, 3, 0, 0]} maxBarSize={22} isAnimationActive={false} />
                            <Bar dataKey="sell_txn_count" name="Sell Txns" fill="#ef4444" radius={[3, 3, 0, 0]} maxBarSize={22} isAnimationActive={false} />
                          </>
                        ) : chartMode === 'profit' ? (
                          <Bar dataKey="realized_pnl" name="Realized P&L" radius={[4, 4, 0, 0]} maxBarSize={32} isAnimationActive={false}>
                            {chartData.map((entry, i) => (
                              <Cell key={i} fill={entry.realized_pnl >= 0 ? '#10b981' : '#ef4444'} />
                            ))}
                          </Bar>
                        ) : (
                          <Bar dataKey="return_pct" name="Return %" radius={[4, 4, 0, 0]} maxBarSize={32} isAnimationActive={false}>
                            {chartData.map((entry, i) => (
                              <Cell key={i} fill={(entry.return_pct ?? 0) >= 0 ? '#38bdf8' : '#ef4444'} />
                            ))}
                          </Bar>
                        )}
                      </BarChart>
                    </ResponsiveContainer>
                  ) : (
                    <Box sx={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                      <Typography variant="body2" color="text.secondary">
                        No data for selected chart mode.
                      </Typography>
                    </Box>
                  )}
                </Box>
              </CardContent>
            </Card>
          </Grid>

          {/* Right: Stock Rotation Intelligence Leaderboard */}
          <Grid size={{ xs: 12, lg: 5 }}>
            <Card sx={{ background: 'rgba(22, 24, 36, 0.78)', border: '1px solid #2a2e43', borderRadius: 2, height: '100%' }}>
              <CardContent sx={{ p: 2.25 }}>
                <Box sx={{ borderBottom: '1px solid #2a2e43', mb: 1.5 }}>
                  <Tabs
                    value={leaderTab}
                    onChange={(_, v) => setLeaderTab(v)}
                    variant="fullWidth"
                    sx={{ minHeight: 34, '& .MuiTabs-indicator': { backgroundColor: '#2962ff' } }}
                  >
                    <Tab
                      icon={<EmojiEventsIcon sx={{ fontSize: 15, color: '#fbbf24' }} />}
                      iconPosition="start"
                      label="Top Profit"
                      sx={{ minHeight: 34, py: 0.5, fontSize: 12, fontWeight: 700, textTransform: 'none' }}
                    />
                    <Tab
                      icon={<BoltIcon sx={{ fontSize: 15, color: '#38bdf8' }} />}
                      iconPosition="start"
                      label="Best Return %"
                      sx={{ minHeight: 34, py: 0.5, fontSize: 12, fontWeight: 700, textTransform: 'none' }}
                    />
                    <Tab
                      icon={<WarningAmberIcon sx={{ fontSize: 15, color: '#f59e0b' }} />}
                      iconPosition="start"
                      label="Drags / Churn"
                      sx={{ minHeight: 34, py: 0.5, fontSize: 12, fontWeight: 700, textTransform: 'none' }}
                    />
                  </Tabs>
                </Box>

                <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                  {(leaderTab === 0
                    ? leaderboard.topProfit
                    : leaderTab === 1
                      ? leaderboard.bestReturn
                      : leaderboard.drags
                  ).map((s, idx) => (
                    <Box
                      key={s.script}
                      onClick={() => onViewStock(s.script)}
                      sx={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        px: 1.5,
                        py: 0.9,
                        borderRadius: 1.5,
                        bgcolor: 'rgba(15, 23, 42, 0.65)',
                        border: '1px solid #2a2e43',
                        cursor: 'pointer',
                        transition: 'border-color 0.15s, background 0.15s',
                        '&:hover': {
                          borderColor: '#2962ff',
                          bgcolor: 'rgba(41, 98, 255, 0.08)',
                        },
                      }}
                    >
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, minWidth: 0 }}>
                        <Typography sx={{ fontSize: 11.5, fontWeight: 800, color: '#64748b', width: 18 }}>
                          #{idx + 1}
                        </Typography>
                        <Box sx={{ minWidth: 0 }}>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                            <Typography sx={{ fontSize: 13, fontWeight: 700, color: '#f8fafc' }} noWrap>
                              {s.display_name}
                            </Typography>
                            <Box
                              sx={{
                                width: 7,
                                height: 7,
                                borderRadius: '50%',
                                bgcolor: s.status === 'Active' ? '#10b981' : '#64748b',
                                flexShrink: 0,
                              }}
                            />
                          </Box>
                          <Typography sx={{ fontSize: 11, color: '#94a3b8' }}>
                            {s.total_txn_count} Txns ({s.buy_txn_count}B / {s.sell_txn_count}S)
                            {s.avg_holding_days != null ? ` • ${s.avg_holding_days.toFixed(0)}d hold` : ''}
                          </Typography>
                        </Box>
                      </Box>

                      <Box sx={{ textAlign: 'right', flexShrink: 0 }}>
                        <Typography
                          sx={{
                            fontSize: 13,
                            fontWeight: 800,
                            color: s.realized_pnl >= 0 ? '#10b981' : '#ef4444',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'flex-end',
                            gap: 0.3,
                          }}
                        >
                          {s.realized_pnl >= 0 ? (
                            <TrendingUpIcon sx={{ fontSize: 14 }} />
                          ) : (
                            <TrendingDownIcon sx={{ fontSize: 14 }} />
                          )}
                          {fmtInr(s.realized_pnl, true)}
                        </Typography>
                        <Typography
                          sx={{
                            fontSize: 11,
                            fontWeight: 700,
                            color: (s.return_pct ?? 0) >= 0 ? '#38bdf8' : '#f87171',
                          }}
                        >
                          Return: {fmtPct(s.return_pct)}
                        </Typography>
                      </Box>
                    </Box>
                  ))}

                  {(leaderTab === 0
                    ? leaderboard.topProfit
                    : leaderTab === 1
                      ? leaderboard.bestReturn
                      : leaderboard.drags
                  ).length === 0 && (
                    <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center', py: 5 }}>
                      No matching stocks in this category for the current filter.
                    </Typography>
                  )}
                </Box>
              </CardContent>
            </Card>
          </Grid>
        </Grid>
      </Collapse>

      {/* Main Stock Summary AG Grid */}
      <Card sx={{ background: 'rgba(22, 24, 36, 0.85)', border: '1px solid #2a2e43', borderRadius: 2 }}>
        <CardContent sx={{ p: 2 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.5, flexWrap: 'wrap', gap: 1 }}>
            <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
              All Traded Stocks ({filteredStocks.length})
            </Typography>
            <Typography variant="caption" color="text.secondary">
              Click any stock name to open its full chart, targets &amp; LIFO settlement history
            </Typography>
          </Box>

          {loading ? (
            <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: 420 }}>
              <CircularProgress />
            </Box>
          ) : (
            <div className="ag-theme-alpine-dark" style={{ height: 580, width: '100%' }}>
              <AgGridReact
                theme="legacy"
                rowData={filteredStocks}
                pinnedBottomRowData={pinnedBottomRowData}
                columnDefs={columnDefs as any}
                defaultColDef={{
                  sortable: true,
                  filter: true,
                  resizable: true,
                }}
                onGridReady={(params) => setGridApi(params.api)}
                pagination={true}
                paginationPageSize={50}
                paginationPageSizeSelector={[25, 50, 100, 250]}
                animateRows={true}
                rowHeight={42}
                getRowStyle={(p: any) => {
                  if (p.data?.isTotalRow) {
                    return {
                      backgroundColor: 'rgba(41, 98, 255, 0.14)',
                      borderTop: '2px solid #2962ff',
                      fontWeight: 800,
                    };
                  }
                  if (p.data?.status === 'Active') {
                    return { borderLeft: '3px solid #10b981' };
                  }
                  return { borderLeft: '3px solid rgba(148, 163, 184, 0.3)' };
                }}
              />
            </div>
          )}
        </CardContent>
      </Card>
    </Box>
  );
};

export default StockSummaryOverview;
