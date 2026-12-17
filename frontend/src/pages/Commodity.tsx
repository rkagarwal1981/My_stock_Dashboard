import React, { useEffect, useState, useMemo, useCallback } from 'react';
import axios from 'axios';
import {
  Box,
  Typography,
  Card,
  CardContent,
  Grid,
  Button,
  Chip,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  CircularProgress,
  Tabs,
  Tab,
  Slider,
  Tooltip,
  Radio,
  RadioGroup,
  FormControlLabel,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import CandlestickChartIcon from '@mui/icons-material/CandlestickChart';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import AssessmentIcon from '@mui/icons-material/Assessment';
import SwapHorizIcon from '@mui/icons-material/SwapHoriz';
import {
  ResponsiveContainer,
  ComposedChart,
  BarChart,
  Bar,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip as RechartsTooltip,
  ReferenceLine,
  Cell,
  LabelList,
} from 'recharts';

interface CommodityProps {
  showToast?: (msg: string, severity?: 'success' | 'error' | 'info' | 'warning') => void;
}

const fmtINR = (val: number | null | undefined, showSign = false): string => {
  if (val == null || isNaN(Number(val))) return '—';
  const num = Number(val);
  const absFormatted = Math.abs(Math.round(num)).toLocaleString('en-IN');
  if (num < 0) return `-₹${absFormatted}`;
  if (showSign && num > 0) return `+₹${absFormatted}`;
  return `₹${absFormatted}`;
};

const fmtCompactINR = (val: number): string => {
  const abs = Math.abs(val);
  const sign = val < 0 ? '-' : val > 0 ? '+' : '';
  if (abs >= 100000) {
    return `${sign}₹${(abs / 100000).toFixed(2)}L`;
  }
  if (abs >= 1000) {
    return `${sign}₹${(abs / 1000).toFixed(1)}K`;
  }
  return `${sign}₹${Math.round(abs).toLocaleString('en-IN')}`;
};

const fmtThousandsK = (val: number): string => {
  if (val == null || isNaN(Number(val))) return '';
  const num = Number(val);
  if (Math.abs(num) < 1000 && num !== 0) {
    return `${(num / 1000).toFixed(1)}K`;
  }
  return `${Math.round(num / 1000)}K`;
};

const fmtDateShort = (dateStr: string): string => {
  if (!dateStr || dateStr === '—') return '—';
  const d = new Date(dateStr.replace(' ', 'T'));
  if (isNaN(d.getTime())) return dateStr.slice(0, 10);
  return d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
};

const Commodity: React.FC<CommodityProps> = ({ showToast }) => {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [syncing, setSyncing] = useState<boolean>(false);
  const [error, setError] = useState<string>('');

  // Filter: 'ALL' | 'GOLD' | 'SILVER'
  const [commodityFilter, setCommodityFilter] = useState<'ALL' | 'GOLD' | 'SILVER'>('ALL');
  // Sub-contract filter: 'ALL' | 'GOLDGUINEA' | 'GOLDM' | 'SILVERMIC'
  const [subTypeFilter, setSubTypeFilter] = useState<string>('ALL');
  // Table tab: 0 = Settled Future Trades (Booked P&L), 1 = Raw Order Execution Log
  const [historyTab, setHistoryTab] = useState<0 | 1>(0);

  // Interactive Cut / Exit Simulator slider (% move from current live LTP: -15% to +25%)
  const [goldSimMovePct, setGoldSimMovePct] = useState<number>(0);
  const [silverSimMovePct, setSilverSimMovePct] = useState<number>(0);

  const fetchCommodityData = useCallback(async (forceRefresh = false) => {
    try {
      if (forceRefresh) {
        setSyncing(true);
      } else {
        setLoading(true);
      }
      setError('');
      const res = await axios.get(`/api/commodity/summary?refresh=${forceRefresh}`);
      setData(res.data);
      if (forceRefresh && showToast) {
        showToast('Synced live Dhan Gold & Silver Futures positions and historical trades!', 'success');
      }
    } catch (err: any) {
      const msg = err?.response?.data?.detail || 'Failed to load Dhan Commodity data.';
      setError(msg);
      if (showToast) showToast(msg, 'error');
    } finally {
      setLoading(false);
      setSyncing(false);
    }
  }, [showToast]);

  useEffect(() => {
    fetchCommodityData(false);
  }, [fetchCommodityData]);

  // Reset subTypeFilter when commodityFilter changes
  useEffect(() => {
    setSubTypeFilter('ALL');
  }, [commodityFilter]);

  const filteredOpenPositions = useMemo(() => {
    const list: any[] = data?.open_positions ?? [];
    return list.filter((p) => {
      if (commodityFilter !== 'ALL' && p.commodity !== commodityFilter) return false;
      if (subTypeFilter !== 'ALL' && p.sub_type !== subTypeFilter) return false;
      return true;
    });
  }, [data, commodityFilter, subTypeFilter]);

  const filteredSettledTrades = useMemo(() => {
    const list: any[] = data?.settled_trades ?? [];
    const matching = list.filter((t) => {
      if (commodityFilter !== 'ALL' && t.commodity !== commodityFilter) return false;
      if (subTypeFilter !== 'ALL' && t.sub_type !== subTypeFilter) return false;
      return true;
    });

    // Recompute running cumulative P&L chronologically (oldest -> newest) for the active filter
    const chrono = [...matching].reverse();
    const runningByCommodity: Record<string, number> = {};
    const enrichedChrono = chrono.map((t) => {
      const key = subTypeFilter !== 'ALL' ? t.sub_type : t.commodity;
      runningByCommodity[key] = (runningByCommodity[key] || 0) + Number(t.gross_pnl || 0);
      return {
        ...t,
        commodity_cumulative_pnl: Math.round(runningByCommodity[key] * 100) / 100,
      };
    });

    return enrichedChrono.reverse();
  }, [data, commodityFilter, subTypeFilter]);

  const filteredRawTrades = useMemo(() => {
    const list: any[] = data?.raw_trades ?? [];
    return list.filter((t) => {
      if (commodityFilter !== 'ALL' && t.commodity !== commodityFilter) return false;
      if (subTypeFilter !== 'ALL' && t.sub_type !== subTypeFilter) return false;
      return true;
    });
  }, [data, commodityFilter, subTypeFilter]);

  // Recompute dynamic summary metrics based on active filters (so filtering by GOLDGUINEA vs GOLDM updates KPIs too!)
  const dynamicStats = useMemo(() => {
    const computeFor = (comm: 'ALL' | 'GOLD' | 'SILVER') => {
      const stList = (data?.settled_trades ?? []).filter((t: any) => {
        if (comm !== 'ALL' && t.commodity !== comm) return false;
        if (subTypeFilter !== 'ALL' && t.sub_type !== subTypeFilter) return false;
        return true;
      });
      const opList = (data?.open_positions ?? []).filter((p: any) => {
        if (comm !== 'ALL' && p.commodity !== comm) return false;
        if (subTypeFilter !== 'ALL' && p.sub_type !== subTypeFilter) return false;
        return true;
      });

      const bookedGross = stList.reduce((acc: number, s: any) => acc + Number(s.gross_pnl || 0), 0);
      const bookedCharges = stList.reduce((acc: number, s: any) => acc + Number(s.charges || 0), 0);
      const bookedNet = stList.reduce((acc: number, s: any) => acc + Number(s.net_pnl || 0), 0);
      const wins = stList.filter((s: any) => Number(s.gross_pnl || 0) > 0);
      const losses = stList.filter((s: any) => Number(s.gross_pnl || 0) <= 0);
      const totalWinAmt = wins.reduce((acc: number, s: any) => acc + Number(s.gross_pnl || 0), 0);
      const totalLossAmt = losses.reduce((acc: number, s: any) => acc + Number(s.gross_pnl || 0), 0);
      const winRate = stList.length > 0 ? (wins.length / stList.length) * 100 : 0;

      const openQty = opList.reduce((acc: number, o: any) => acc + Number(o.net_qty || 0), 0);
      const openInvested = opList.reduce((acc: number, o: any) => acc + Number(o.invested_value || 0), 0);
      const openCurrent = opList.reduce((acc: number, o: any) => acc + Number(o.current_value || 0), 0);
      const runningPnl = opList.reduce((acc: number, o: any) => acc + Number(o.unrealized_pnl || 0), 0);
      const runningPnlPct = openInvested > 0 ? (runningPnl / openInvested) * 100 : 0;
      const avgBuy = openQty > 0 ? openInvested / openQty : 0;
      const avgLtp = openQty > 0 ? openCurrent / openQty : 0;
      const netLifetime = bookedGross + runningPnl;
      const netLifetimeAfterCharges = bookedNet + runningPnl;
      const fullRecoveryPrice = openQty > 0 ? Math.max(0, avgBuy - bookedGross / openQty) : 0;

      return {
        totalTrades: stList.length,
        winCount: wins.length,
        lossCount: losses.length,
        winRate,
        totalWinAmt,
        totalLossAmt,
        bookedGross,
        bookedCharges,
        bookedNet,
        openContracts: opList.length,
        openQty,
        openInvested,
        openCurrent,
        runningPnl,
        runningPnlPct,
        avgBuy,
        avgLtp,
        netLifetime,
        netLifetimeAfterCharges,
        fullRecoveryPrice,
      };
    };

    return {
      all: computeFor('ALL'),
      gold: computeFor('GOLD'),
      silver: computeFor('SILVER'),
    };
  }, [data, subTypeFilter]);

  // Chronological chart data for Trade-by-Trade Booked P&L & Running Cumulative P&L
  const tradeTrendChartData = useMemo(() => {
    const chrono = [...filteredSettledTrades].reverse();
    let runningCum = 0;
    return chrono.map((t: any, idx: number) => {
      runningCum += Number(t.gross_pnl || 0);
      const exitShort = t.exit_date ? t.exit_date.slice(0, 10) : '';
      const parts = exitShort.split('-');
      const dateLabel = parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0].slice(2)}` : exitShort;
      return {
        ...t,
        idx: idx + 1,
        dateLabel,
        shortLabel: `${t.commodity === 'GOLD' ? 'Au' : 'Ag'} ${dateLabel}`,
        runningCumulativePnl: Math.round(runningCum),
      };
    });
  }, [filteredSettledTrades]);

  const renderBookedPnlBarLabel = (props: any) => {
    const { x, y, width, height, value } = props;
    if (value == null || value === 0) return null;
    const num = Number(value);
    const labelText = fmtThousandsK(num);
    const topY = Math.min(y, y + (height || 0));
    const bottomY = Math.max(y, y + (height || 0));
    const labelY = num >= 0 ? topY - 8 : bottomY + 16;
    return (
      <text
        x={x + (width || 0) / 2}
        y={labelY}
        fill={num >= 0 ? '#34d399' : '#f87171'}
        fontSize={14}
        fontWeight={800}
        textAnchor="middle"
      >
        {labelText}
      </text>
    );
  };

  if (loading) {
    return (
      <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: 420, gap: 2 }}>
        <CircularProgress size={46} sx={{ color: '#eab308' }} />
        <Typography sx={{ fontSize: 18, color: 'text.secondary' }}>
          Loading Dhan MCX Gold &amp; Silver Futures positions and historical tradebook…
        </Typography>
      </Box>
    );
  }

  if (error && !data) {
    return (
      <Card sx={{ background: 'rgba(22,24,36,0.8)', border: '1px solid #ef4444', borderRadius: 2, p: 3 }}>
        <Typography color="error" sx={{ fontWeight: 700, mb: 1, fontSize: 18 }}>{error}</Typography>
        <Button variant="contained" startIcon={<RefreshIcon />} onClick={() => fetchCommodityData(true)} sx={{ fontSize: 16 }}>
          Retry Sync
        </Button>
      </Card>
    );
  }

  const goldStats = dynamicStats.gold;
  const silverStats = dynamicStats.silver;
  const allStats = dynamicStats.all;

  // Simulated Exit Calculations for Open Gold & Silver Positions
  const goldSimTargetLtp = Math.round(goldStats.avgLtp * (1 + goldSimMovePct / 100));
  const goldSimOpenPnl = Math.round((goldSimTargetLtp - goldStats.avgBuy) * goldStats.openQty);
  const goldSimLifetimePnl = Math.round(goldStats.bookedGross + goldSimOpenPnl);

  const silverSimTargetLtp = Math.round(silverStats.avgLtp * (1 + silverSimMovePct / 100));
  const silverSimOpenPnl = Math.round((silverSimTargetLtp - silverStats.avgBuy) * silverStats.openQty);
  const silverSimLifetimePnl = Math.round(silverStats.bookedGross + silverSimOpenPnl);

  return (
    <Box className="fade-in">
      {/* ─── TOP HEADER & CONTROLS ─── */}
      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 2,
          mb: 2.5,
          p: 2.25,
          borderRadius: 2.5,
          background: 'linear-gradient(135deg, rgba(234,179,8,0.12) 0%, rgba(22,24,36,0.92) 48%, rgba(148,163,184,0.12) 100%)',
          border: '1px solid rgba(234,179,8,0.28)',
        }}
      >
        <Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
            <CandlestickChartIcon sx={{ color: '#eab308', fontSize: 34 }} />
            <Typography sx={{ fontWeight: 800, letterSpacing: 0.3, fontSize: 28 }}>
              Commodity Futures Control Centre (MCX — Dhan)
            </Typography>
            <Chip
              label="FUTURES ONLY"
              size="small"
              sx={{
                bgcolor: 'rgba(16,185,129,0.16)',
                color: '#10b981',
                fontWeight: 800,
                fontSize: 14,
                height: 28,
                border: '1px solid rgba(16,185,129,0.35)',
              }}
            />
          </Box>
          <Typography color="text.secondary" sx={{ mt: 0.5, fontSize: 17 }}>
            Track Gold &amp; Silver MCX Futures separately — historical booked profit/loss per trade, live open positions, running loss, and position-cut simulator.
          </Typography>
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
          {/* Commodity Filter Pills */}
          <Box
            sx={{
              display: 'inline-flex',
              bgcolor: '#11131f',
              p: 0.6,
              borderRadius: 2,
              border: '1px solid #2a2e43',
              gap: 0.6,
            }}
          >
            {[
              { key: 'ALL', label: 'All (Gold + Silver)', color: '#38bdf8' },
              { key: 'GOLD', label: '🟡 Gold Futures', color: '#eab308' },
              { key: 'SILVER', label: '⚪ Silver Futures', color: '#cbd5e1' },
            ].map((tab) => {
              const active = commodityFilter === tab.key;
              return (
                <Button
                  key={tab.key}
                  size="small"
                  onClick={() => setCommodityFilter(tab.key as 'ALL' | 'GOLD' | 'SILVER')}
                  sx={{
                    textTransform: 'none',
                    fontWeight: 700,
                    fontSize: 16,
                    px: 2,
                    py: 0.75,
                    borderRadius: 1.5,
                    color: active ? '#0f172a' : '#94a3b8',
                    bgcolor: active ? tab.color : 'transparent',
                    '&:hover': {
                      bgcolor: active ? tab.color : 'rgba(255,255,255,0.06)',
                    },
                  }}
                >
                  {tab.label}
                </Button>
              );
            })}
          </Box>

          {/* Contract Variant Radio Filter */}
          <RadioGroup
            row
            value={subTypeFilter}
            onChange={(e) => setSubTypeFilter(e.target.value)}
            sx={{
              bgcolor: 'rgba(17,19,31,0.85)',
              px: 1.75,
              py: 0.4,
              borderRadius: 2,
              border: '1px solid #2a2e43',
            }}
          >
            <FormControlLabel
              value="ALL"
              control={<Radio size="small" sx={{ py: 0.5 }} />}
              label={<Typography sx={{ fontWeight: 700, fontSize: 15.5 }}>All Contracts</Typography>}
            />
            {(commodityFilter === 'ALL' || commodityFilter === 'GOLD') && (
              <>
                <FormControlLabel
                  value="GOLDGUINEA"
                  control={<Radio size="small" sx={{ py: 0.5, '&.Mui-checked': { color: '#eab308' } }} />}
                  label={<Typography sx={{ fontWeight: 700, color: '#fde047', fontSize: 15.5 }}>GOLDGUINEA (8g)</Typography>}
                />
                <FormControlLabel
                  value="GOLDM"
                  control={<Radio size="small" sx={{ py: 0.5, '&.Mui-checked': { color: '#f59e0b' } }} />}
                  label={<Typography sx={{ fontWeight: 700, color: '#fbbf24', fontSize: 15.5 }}>GOLDM (100g)</Typography>}
                />
              </>
            )}
            {(commodityFilter === 'ALL' || commodityFilter === 'SILVER') && (
              <FormControlLabel
                value="SILVERMIC"
                control={<Radio size="small" sx={{ py: 0.5, '&.Mui-checked': { color: '#cbd5e1' } }} />}
                label={<Typography sx={{ fontWeight: 700, color: '#e2e8f0', fontSize: 15.5 }}>SILVERMIC (1kg)</Typography>}
              />
            )}
          </RadioGroup>

          <Button
            variant="contained"
            size="small"
            startIcon={syncing ? <CircularProgress size={18} color="inherit" /> : <RefreshIcon />}
            disabled={syncing}
            onClick={() => fetchCommodityData(true)}
            sx={{
              textTransform: 'none',
              fontWeight: 700,
              fontSize: 16,
              px: 2,
              py: 0.8,
              borderRadius: 2,
              bgcolor: '#10b981',
              '&:hover': { bgcolor: '#059669' },
            }}
          >
            {syncing ? 'Syncing Dhan…' : 'Sync Dhan Futures'}
          </Button>
        </Box>
      </Box>

      {/* ─── TOP COMBINED KPI STRIP (6 COMPACT CARDS) ─── */}
      <Grid container spacing={1.5} sx={{ mb: 2.5 }}>
        {[
          {
            label: 'Total Booked P&L (Settled)',
            val: fmtINR(allStats.bookedGross, true),
            sub: `${allStats.totalTrades} closed trades (${allStats.winCount}W / ${allStats.lossCount}L • ${allStats.winRate.toFixed(0)}% Win)`,
            color: allStats.bookedGross >= 0 ? '#10b981' : '#ef4444',
          },
          {
            label: 'Total Profit Booked (Wins)',
            val: fmtINR(allStats.totalWinAmt, true),
            sub: `Across ${allStats.winCount} winning future trades`,
            color: '#10b981',
          },
          {
            label: 'Total Loss Booked (Cuts/Rolls)',
            val: fmtINR(allStats.totalLossAmt, true),
            sub: `Across ${allStats.lossCount} losing future trades`,
            color: '#ef4444',
          },
          {
            label: 'Active Open Future Lots',
            val: `${allStats.openQty} Lots (${allStats.openContracts} Contracts)`,
            sub: `Invested: ${fmtINR(allStats.openInvested)} → Value: ${fmtINR(allStats.openCurrent)}`,
            color: '#38bdf8',
          },
          {
            label: 'Current Running Loss / P&L',
            val: `${fmtINR(allStats.runningPnl, true)} (${allStats.runningPnlPct >= 0 ? '+' : ''}${allStats.runningPnlPct.toFixed(2)}%)`,
            sub: 'Live unrealized MTM on open Dhan futures',
            color: allStats.runningPnl >= 0 ? '#10b981' : '#ef4444',
          },
          {
            label: 'Net Lifetime P&L (Booked + Live)',
            val: fmtINR(allStats.netLifetime, true),
            sub: `After Charges (${fmtINR(allStats.bookedCharges)}): ${fmtINR(allStats.netLifetimeAfterCharges, true)}`,
            color: allStats.netLifetime >= 0 ? '#10b981' : '#ef4444',
          },
        ].map((kpi) => (
          <Grid size={{ xs: 12, sm: 6, md: 2 }} key={kpi.label}>
            <Card sx={{ background: 'rgba(22,24,36,0.78)', border: '1px solid #2a2e43', borderRadius: 2, height: '100%' }}>
              <CardContent sx={{ p: 1.75, '&:last-child': { pb: 1.75 } }}>
                <Typography
                  variant="caption"
                  sx={{
                    textTransform: 'uppercase',
                    letterSpacing: 0.6,
                    fontSize: 12.5,
                    fontWeight: 700,
                    color: 'text.secondary',
                    display: 'block',
                  }}
                >
                  {kpi.label}
                </Typography>
                <Typography sx={{ fontWeight: 800, color: kpi.color, fontSize: '1.42rem', my: 0.35 }}>
                  {kpi.val}
                </Typography>
                <Typography variant="caption" sx={{ color: '#94a3b8', fontSize: 13.5, display: 'block' }}>
                  {kpi.sub}
                </Typography>
              </CardContent>
            </Card>
          </Grid>
        ))}
      </Grid>

      {/* ─── SIDE-BY-SIDE GOLD vs SILVER COMMAND SCORECARDS & POSITION CUT ADVISOR ─── */}
      <Grid container spacing={2} sx={{ mb: 3 }}>
        {/* GOLD SCORECARD */}
        {(commodityFilter === 'ALL' || commodityFilter === 'GOLD') && (
          <Grid size={{ xs: 12, md: commodityFilter === 'ALL' ? 6 : 12 }}>
            <Card
              sx={{
                background: 'linear-gradient(145deg, rgba(234,179,8,0.11) 0%, rgba(22,24,36,0.88) 60%)',
                border: '1px solid rgba(234,179,8,0.4)',
                borderRadius: 2.5,
                height: '100%',
              }}
            >
              <CardContent sx={{ p: 2.5 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.75 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
                    <Typography sx={{ fontWeight: 800, color: '#fde047', fontSize: 23 }}>
                      🟡 GOLD FUTURES TRACKER
                    </Typography>
                    <Chip
                      label={`${goldStats.openQty} Open Lots`}
                      size="small"
                      sx={{ bgcolor: 'rgba(234,179,8,0.2)', color: '#fde047', fontWeight: 700, fontSize: 14, height: 28 }}
                    />
                  </Box>
                  <Chip
                    label={
                      goldStats.netLifetime >= 0
                        ? `Net Cushion: ${fmtINR(goldStats.netLifetime, true)}`
                        : `Net Deficit: ${fmtINR(goldStats.netLifetime, true)}`
                    }
                    size="small"
                    sx={{
                      bgcolor: goldStats.netLifetime >= 0 ? 'rgba(16,185,129,0.2)' : 'rgba(239,68,68,0.2)',
                      color: goldStats.netLifetime >= 0 ? '#10b981' : '#ef4444',
                      fontWeight: 800,
                      fontSize: 15,
                      height: 30,
                    }}
                  />
                </Box>

                <Grid container spacing={1.5} sx={{ mb: 2 }}>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>BOOKED P&amp;L ({goldStats.totalTrades} TRADES)</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: goldStats.bookedGross >= 0 ? '#10b981' : '#ef4444' }}>
                        {fmtINR(goldStats.bookedGross, true)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: '#94a3b8', fontSize: 13 }}>
                        {goldStats.winCount}W ({fmtCompactINR(goldStats.totalWinAmt)}) / {goldStats.lossCount}L ({fmtCompactINR(goldStats.totalLossAmt)})
                      </Typography>
                    </Box>
                  </Grid>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>RUNNING LOSS / P&amp;L</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: goldStats.runningPnl >= 0 ? '#10b981' : '#ef4444' }}>
                        {fmtINR(goldStats.runningPnl, true)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: goldStats.runningPnlPct >= 0 ? '#10b981' : '#ef4444', fontSize: 13, fontWeight: 700 }}>
                        {goldStats.runningPnlPct >= 0 ? '+' : ''}{goldStats.runningPnlPct.toFixed(2)}% on {fmtINR(goldStats.openInvested)}
                      </Typography>
                    </Box>
                  </Grid>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>OPEN AVG BUY vs LTP</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: '#f8fafc' }}>
                        {fmtINR(goldStats.avgBuy)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: '#38bdf8', fontSize: 13, fontWeight: 600 }}>
                        Live Avg LTP: {fmtINR(goldStats.avgLtp)}
                      </Typography>
                    </Box>
                  </Grid>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>BREAKEVEN TARGET</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: '#fde047' }}>
                        {fmtINR(goldStats.avgBuy)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: '#94a3b8', fontSize: 13 }}>
                        Need +{fmtINR(Math.max(0, goldStats.avgBuy - goldStats.avgLtp))}/lot (+{goldStats.avgLtp > 0 ? (((goldStats.avgBuy - goldStats.avgLtp) / goldStats.avgLtp) * 100).toFixed(1) : '0'}%)
                      </Typography>
                    </Box>
                  </Grid>
                </Grid>

                {/* Interactive Gold Cut-Position Simulator */}
                {goldStats.openQty > 0 && (
                  <Box sx={{ p: 1.75, borderRadius: 2, bgcolor: 'rgba(15,17,28,0.8)', border: '1px solid rgba(234,179,8,0.25)' }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.75, flexWrap: 'wrap', gap: 1 }}>
                      <Typography variant="caption" sx={{ fontWeight: 700, color: '#fde047', textTransform: 'uppercase', letterSpacing: 0.5, fontSize: 14 }}>
                        🎯 Gold Position-Cut Simulator (Exit @ {fmtINR(goldSimTargetLtp)} | {goldSimMovePct >= 0 ? `+${goldSimMovePct}%` : `${goldSimMovePct}%`} from LTP)
                      </Typography>
                      <Box sx={{ display: 'flex', gap: 0.75 }}>
                        <Chip
                          label="Cut Now (LTP)"
                          size="small"
                          onClick={() => setGoldSimMovePct(0)}
                          sx={{ cursor: 'pointer', fontSize: 13, height: 26, bgcolor: goldSimMovePct === 0 ? '#eab308' : '#1e293b', color: goldSimMovePct === 0 ? '#0f172a' : '#cbd5e1', fontWeight: 700 }}
                        />
                        <Chip
                          label="Open Breakeven"
                          size="small"
                          onClick={() => {
                            const pct = goldStats.avgLtp > 0 ? Number((((goldStats.avgBuy - goldStats.avgLtp) / goldStats.avgLtp) * 100).toFixed(1)) : 0;
                            setGoldSimMovePct(pct);
                          }}
                          sx={{ cursor: 'pointer', fontSize: 13, height: 26, bgcolor: '#1e293b', color: '#fde047', fontWeight: 700 }}
                        />
                      </Box>
                    </Box>
                    <Slider
                      size="small"
                      value={goldSimMovePct}
                      min={-15}
                      max={25}
                      step={0.5}
                      onChange={(_, v) => setGoldSimMovePct(v as number)}
                      sx={{ color: '#eab308', py: 0.75 }}
                    />
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
                      <Typography variant="caption" sx={{ color: '#cbd5e1', fontSize: 15 }}>
                        If you cut all <strong>{goldStats.openQty} Gold lots</strong> at <strong>{fmtINR(goldSimTargetLtp)}</strong>:
                        Open Trade P&amp;L = <strong style={{ color: goldSimOpenPnl >= 0 ? '#10b981' : '#ef4444' }}>{fmtINR(goldSimOpenPnl, true)}</strong>
                      </Typography>
                      <Typography variant="caption" sx={{ fontSize: 15, fontWeight: 700 }}>
                        Net Overall Gold P&amp;L:{' '}
                        <span style={{ color: goldSimLifetimePnl >= 0 ? '#10b981' : '#ef4444' }}>
                          {fmtINR(goldSimLifetimePnl, true)}
                        </span>
                      </Typography>
                    </Box>
                  </Box>
                )}
              </CardContent>
            </Card>
          </Grid>
        )}

        {/* SILVER SCORECARD */}
        {(commodityFilter === 'ALL' || commodityFilter === 'SILVER') && (
          <Grid size={{ xs: 12, md: commodityFilter === 'ALL' ? 6 : 12 }}>
            <Card
              sx={{
                background: 'linear-gradient(145deg, rgba(148,163,184,0.14) 0%, rgba(22,24,36,0.88) 60%)',
                border: '1px solid rgba(148,163,184,0.4)',
                borderRadius: 2.5,
                height: '100%',
              }}
            >
              <CardContent sx={{ p: 2.5 }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 1.75 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
                    <Typography sx={{ fontWeight: 800, color: '#e2e8f0', fontSize: 23 }}>
                      ⚪ SILVER FUTURES TRACKER
                    </Typography>
                    <Chip
                      label={`${silverStats.openQty} Open Lots`}
                      size="small"
                      sx={{ bgcolor: 'rgba(148,163,184,0.2)', color: '#e2e8f0', fontWeight: 700, fontSize: 14, height: 28 }}
                    />
                  </Box>
                  <Chip
                    label={
                      silverStats.netLifetime >= 0
                        ? `Net Cushion: ${fmtINR(silverStats.netLifetime, true)}`
                        : `Net Deficit: ${fmtINR(silverStats.netLifetime, true)}`
                    }
                    size="small"
                    sx={{
                      bgcolor: silverStats.netLifetime >= 0 ? 'rgba(16,185,129,0.2)' : 'rgba(239,68,68,0.2)',
                      color: silverStats.netLifetime >= 0 ? '#10b981' : '#ef4444',
                      fontWeight: 800,
                      fontSize: 15,
                      height: 30,
                    }}
                  />
                </Box>

                <Grid container spacing={1.5} sx={{ mb: 2 }}>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>BOOKED P&amp;L ({silverStats.totalTrades} TRADES)</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: silverStats.bookedGross >= 0 ? '#10b981' : '#ef4444' }}>
                        {fmtINR(silverStats.bookedGross, true)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: '#94a3b8', fontSize: 13 }}>
                        {silverStats.winCount}W ({fmtCompactINR(silverStats.totalWinAmt)}) / {silverStats.lossCount}L ({fmtCompactINR(silverStats.totalLossAmt)})
                      </Typography>
                    </Box>
                  </Grid>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>RUNNING LOSS / P&amp;L</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: silverStats.runningPnl >= 0 ? '#10b981' : '#ef4444' }}>
                        {fmtINR(silverStats.runningPnl, true)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: silverStats.runningPnlPct >= 0 ? '#10b981' : '#ef4444', fontSize: 13, fontWeight: 700 }}>
                        {silverStats.runningPnlPct >= 0 ? '+' : ''}{silverStats.runningPnlPct.toFixed(2)}% on {fmtINR(silverStats.openInvested)}
                      </Typography>
                    </Box>
                  </Grid>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>OPEN AVG BUY vs LTP</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: '#f8fafc' }}>
                        {fmtINR(silverStats.avgBuy)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: '#38bdf8', fontSize: 13, fontWeight: 600 }}>
                        Live Avg LTP: {fmtINR(silverStats.avgLtp)}
                      </Typography>
                    </Box>
                  </Grid>
                  <Grid size={{ xs: 6, sm: 3 }}>
                    <Box sx={{ p: 1.5, borderRadius: 1.5, bgcolor: 'rgba(15,17,28,0.65)', border: '1px solid #2a2e43' }}>
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 13, fontWeight: 700 }}>FULL RECOVERY TARGET</Typography>
                      <Typography sx={{ fontWeight: 800, fontSize: 20, color: '#38bdf8' }}>
                        {fmtINR(silverStats.fullRecoveryPrice)}
                      </Typography>
                      <Typography variant="caption" sx={{ color: '#94a3b8', fontSize: 13 }}>
                        Open BE: {fmtINR(silverStats.avgBuy)} (+{silverStats.avgLtp > 0 ? (((silverStats.avgBuy - silverStats.avgLtp) / silverStats.avgLtp) * 100).toFixed(1) : '0'}%)
                      </Typography>
                    </Box>
                  </Grid>
                </Grid>

                {/* Interactive Silver Cut-Position Simulator */}
                {silverStats.openQty > 0 && (
                  <Box sx={{ p: 1.75, borderRadius: 2, bgcolor: 'rgba(15,17,28,0.8)', border: '1px solid rgba(148,163,184,0.3)' }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.75, flexWrap: 'wrap', gap: 1 }}>
                      <Typography variant="caption" sx={{ fontWeight: 700, color: '#e2e8f0', textTransform: 'uppercase', letterSpacing: 0.5, fontSize: 14 }}>
                        🎯 Silver Position-Cut Simulator (Exit @ {fmtINR(silverSimTargetLtp)} | {silverSimMovePct >= 0 ? `+${silverSimMovePct}%` : `${silverSimMovePct}%`} from LTP)
                      </Typography>
                      <Box sx={{ display: 'flex', gap: 0.75 }}>
                        <Chip
                          label="Cut Now (LTP)"
                          size="small"
                          onClick={() => setSilverSimMovePct(0)}
                          sx={{ cursor: 'pointer', fontSize: 13, height: 26, bgcolor: silverSimMovePct === 0 ? '#cbd5e1' : '#1e293b', color: silverSimMovePct === 0 ? '#0f172a' : '#cbd5e1', fontWeight: 700 }}
                        />
                        <Chip
                          label="Open Breakeven"
                          size="small"
                          onClick={() => {
                            const pct = silverStats.avgLtp > 0 ? Number((((silverStats.avgBuy - silverStats.avgLtp) / silverStats.avgLtp) * 100).toFixed(1)) : 0;
                            setSilverSimMovePct(pct);
                          }}
                          sx={{ cursor: 'pointer', fontSize: 13, height: 26, bgcolor: '#1e293b', color: '#e2e8f0', fontWeight: 700 }}
                        />
                        <Chip
                          label="Full Lifetime Recovery"
                          size="small"
                          onClick={() => {
                            const pct = silverStats.avgLtp > 0 ? Number((((silverStats.fullRecoveryPrice - silverStats.avgLtp) / silverStats.avgLtp) * 100).toFixed(1)) : 0;
                            setSilverSimMovePct(pct);
                          }}
                          sx={{ cursor: 'pointer', fontSize: 13, height: 26, bgcolor: '#1e293b', color: '#38bdf8', fontWeight: 700 }}
                        />
                      </Box>
                    </Box>
                    <Slider
                      size="small"
                      value={silverSimMovePct}
                      min={-15}
                      max={35}
                      step={0.5}
                      onChange={(_, v) => setSilverSimMovePct(v as number)}
                      sx={{ color: '#38bdf8', py: 0.75 }}
                    />
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
                      <Typography variant="caption" sx={{ color: '#cbd5e1', fontSize: 15 }}>
                        If you cut all <strong>{silverStats.openQty} Silver lots</strong> at <strong>{fmtINR(silverSimTargetLtp)}</strong>:
                        Open Trade P&amp;L = <strong style={{ color: silverSimOpenPnl >= 0 ? '#10b981' : '#ef4444' }}>{fmtINR(silverSimOpenPnl, true)}</strong>
                      </Typography>
                      <Typography variant="caption" sx={{ fontSize: 15, fontWeight: 700 }}>
                        Net Overall Silver P&amp;L:{' '}
                        <span style={{ color: silverSimLifetimePnl >= 0 ? '#10b981' : '#ef4444' }}>
                          {fmtINR(silverSimLifetimePnl, true)}
                        </span>
                      </Typography>
                    </Box>
                  </Box>
                )}
              </CardContent>
            </Card>
          </Grid>
        )}
      </Grid>

      {/* ─── SECTION 1: CURRENT OPEN POSITIONS & RUNNING LOSS ─── */}
      <Card sx={{ background: 'rgba(22,24,36,0.78)', border: '1px solid #2a2e43', borderRadius: 2.5, mb: 3 }}>
        <CardContent sx={{ p: 2.5 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2, flexWrap: 'wrap', gap: 1 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
              <AccountBalanceWalletIcon sx={{ color: '#38bdf8', fontSize: 28 }} />
              <Typography sx={{ fontWeight: 700, fontSize: 23 }}>
                Current Open Futures Positions &amp; Running Loss (Dhan Live)
              </Typography>
              <Chip
                label={`${filteredOpenPositions.length} Open Contracts (${filteredOpenPositions.reduce((a, b) => a + Number(b.net_qty || 0), 0)} Lots)`}
                size="small"
                sx={{ bgcolor: 'rgba(56,189,248,0.15)', color: '#38bdf8', fontWeight: 700, fontSize: 14, height: 28 }}
              />
            </Box>
            <Typography sx={{ fontWeight: 700, fontSize: 18, color: allStats.runningPnl >= 0 ? '#10b981' : '#ef4444' }}>
              Total Running Unrealized P&amp;L: {fmtINR(filteredOpenPositions.reduce((a, b) => a + Number(b.unrealized_pnl || 0), 0), true)}
            </Typography>
          </Box>

          <Box sx={{ overflowX: 'auto' }}>
            <Table size="small">
              <TableHead>
                <TableRow sx={{ bgcolor: '#121420' }}>
                  {[
                    'Commodity',
                    'Contract',
                    'Expiry (Days Left)',
                    'Entry Date (Held)',
                    'Direction / Lots',
                    'Buy Avg Price',
                    'Live LTP',
                    'Invested Value',
                    'Current Value',
                    'Running P&L (₹)',
                    'Running P&L (%)',
                    'Recovery Needed to Breakeven',
                  ].map((h, i) => (
                    <TableCell
                      key={h}
                      align={i >= 5 ? 'right' : 'left'}
                      sx={{ color: '#94a3b8', fontWeight: 700, fontSize: 15, py: 1.5, whiteSpace: 'nowrap' }}
                    >
                      {h}
                    </TableCell>
                  ))}
                </TableRow>
              </TableHead>
              <TableBody>
                {filteredOpenPositions.map((pos: any) => {
                  const isGold = pos.commodity === 'GOLD';
                  const isProfit = pos.unrealized_pnl >= 0;
                  const recoveryPct = pos.ltp > 0 ? ((pos.buy_avg - pos.ltp) / pos.ltp) * 100 : 0;
                  return (
                    <TableRow
                      key={pos.security_id}
                      sx={{
                        '&:hover': { bgcolor: 'rgba(56,189,248,0.06)' },
                        borderLeft: `3px solid ${isGold ? '#eab308' : '#cbd5e1'}`,
                      }}
                    >
                      <TableCell sx={{ py: 1.6 }}>
                        <Chip
                          label={isGold ? '🟡 GOLD' : '⚪ SILVER'}
                          size="small"
                          sx={{
                            bgcolor: isGold ? 'rgba(234,179,8,0.16)' : 'rgba(148,163,184,0.16)',
                            color: isGold ? '#fde047' : '#e2e8f0',
                            fontWeight: 800,
                            fontSize: 14,
                            height: 28,
                          }}
                        />
                      </TableCell>
                      <TableCell sx={{ fontWeight: 700, fontSize: 17, color: '#f8fafc' }}>
                        {pos.contract}
                        {pos.lots && pos.lots.length > 1 && (
                          <Tooltip
                            arrow
                            title={
                              <Box sx={{ p: 0.75 }}>
                                <Typography sx={{ fontWeight: 700, display: 'block', mb: 0.5, fontSize: 14 }}>
                                  Individual Lot Breakdown:
                                </Typography>
                                {pos.lots.map((l: any, idx: number) => (
                                  <Typography key={idx} sx={{ display: 'block', fontSize: 13.5 }}>
                                    • Lot {idx + 1} ({l.date.slice(0, 10)}): {l.qty} @ {fmtINR(l.price)} → P&amp;L: {fmtINR(l.pnl, true)} ({l.pnl_pct >= 0 ? '+' : ''}{l.pnl_pct}%)
                                  </Typography>
                                ))}
                              </Box>
                            }
                          >
                            <Chip
                              label={`${pos.lots.length} Tranches ⓘ`}
                              size="small"
                              sx={{ ml: 1, height: 24, fontSize: 13, bgcolor: 'rgba(56,189,248,0.15)', color: '#38bdf8', cursor: 'pointer' }}
                            />
                          </Tooltip>
                        )}
                      </TableCell>
                      <TableCell sx={{ fontSize: 16 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                          <span>{fmtDateShort(pos.expiry_date)}</span>
                          {pos.days_to_expiry != null && (
                            <Chip
                              label={`${pos.days_to_expiry}d left`}
                              size="small"
                              sx={{
                                height: 24,
                                fontSize: 13,
                                fontWeight: 700,
                                bgcolor: pos.days_to_expiry <= 15 ? 'rgba(239,68,68,0.2)' : 'rgba(148,163,184,0.14)',
                                color: pos.days_to_expiry <= 15 ? '#ef4444' : '#cbd5e1',
                              }}
                            />
                          )}
                        </Box>
                      </TableCell>
                      <TableCell sx={{ fontSize: 16 }}>
                        {fmtDateShort(pos.entry_date)}{' '}
                        <Typography component="span" sx={{ color: '#f59e0b', fontWeight: 700, fontSize: 15 }}>
                          ({pos.holding_days}d)
                        </Typography>
                      </TableCell>
                      <TableCell>
                        <Chip
                          label={`${pos.position_type} • ${pos.net_qty} Lot${pos.net_qty > 1 ? 's' : ''}`}
                          size="small"
                          sx={{ bgcolor: 'rgba(16,185,129,0.14)', color: '#10b981', fontWeight: 700, fontSize: 14, height: 28 }}
                        />
                      </TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700, fontSize: 17 }}>
                        {fmtINR(pos.buy_avg)}
                      </TableCell>
                      <TableCell align="right" sx={{ fontWeight: 700, fontSize: 17, color: '#38bdf8' }}>
                        {fmtINR(pos.ltp)}
                      </TableCell>
                      <TableCell align="right" sx={{ fontSize: 16, color: '#cbd5e1' }}>
                        {fmtINR(pos.invested_value)}
                      </TableCell>
                      <TableCell align="right" sx={{ fontSize: 16, fontWeight: 700, color: '#f8fafc' }}>
                        {fmtINR(pos.current_value)}
                      </TableCell>
                      <TableCell
                        align="right"
                        sx={{
                          fontWeight: 800,
                          fontSize: 17.5,
                          color: isProfit ? '#10b981' : '#ef4444',
                        }}
                      >
                        {fmtINR(pos.unrealized_pnl, true)}
                      </TableCell>
                      <TableCell align="right">
                        <Chip
                          label={`${isProfit ? '+' : ''}${pos.unrealized_pnl_pct.toFixed(2)}%`}
                          size="small"
                          sx={{
                            bgcolor: isProfit ? 'rgba(16,185,129,0.16)' : 'rgba(239,68,68,0.16)',
                            color: isProfit ? '#10b981' : '#ef4444',
                            fontWeight: 800,
                            fontSize: 15,
                            height: 28,
                          }}
                        />
                      </TableCell>
                      <TableCell align="right" sx={{ fontSize: 15.5, color: '#f59e0b', fontWeight: 600 }}>
                        {pos.points_to_breakeven > 0
                          ? `+${fmtINR(pos.points_to_breakeven)}/lot (+${recoveryPct.toFixed(1)}%)`
                          : 'In Profit ✓'}
                      </TableCell>
                    </TableRow>
                  );
                })}
                {filteredOpenPositions.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={12} align="center" sx={{ py: 3, color: 'text.secondary', fontSize: 16 }}>
                      No open Gold or Silver future positions matching the selected filter.
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </Box>
        </CardContent>
      </Card>

      {/* ─── SECTION 2: VISUAL ANALYTICS (BOOKED P&L PER TRADE + OPEN ENTRY vs LTP) ─── */}
      <Grid container spacing={2} sx={{ mb: 3 }}>
        {/* Chart 1: Trade-by-Trade Booked Profit/Loss & Cumulative Trend */}
        <Grid size={{ xs: 12, md: 7 }}>
          <Card sx={{ background: 'rgba(22,24,36,0.78)', border: '1px solid #2a2e43', borderRadius: 2.5, height: '100%' }}>
            <CardContent sx={{ p: 2.5 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2, flexWrap: 'wrap', gap: 1 }}>
                <Box>
                  <Typography sx={{ fontWeight: 700, fontSize: 23 }}>
                    Historical Trade-by-Trade Booked P&amp;L &amp; Cumulative Trend
                  </Typography>
                  <Typography color="text.secondary" sx={{ fontSize: 15 }}>
                    Bars show profit/loss booked on each closed Future trade (in K); blue line tracks running cumulative realized P&amp;L
                  </Typography>
                </Box>
              </Box>
              <ResponsiveContainer width="100%" height={340}>
                <ComposedChart data={tradeTrendChartData} margin={{ top: 28, right: 24, left: 14, bottom: 26 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                  <XAxis
                    dataKey="shortLabel"
                    tick={{ fill: '#94a3b8', fontSize: 13.5 }}
                    angle={-25}
                    textAnchor="end"
                    height={58}
                  />
                  <YAxis
                    tick={{ fill: '#94a3b8', fontSize: 14 }}
                    tickFormatter={(v) => fmtCompactINR(Number(v))}
                    width={82}
                  />
                  <ReferenceLine y={0} stroke="#64748b" strokeDasharray="3 3" />
                  <RechartsTooltip
                    content={({ active, payload }) => {
                      if (!active || !payload || !payload.length) return null;
                      const d = payload[0].payload;
                      return (
                        <Box sx={{ bgcolor: '#161824', border: '1px solid #2a2e43', borderRadius: 2, p: 1.75, boxShadow: '0 4px 20px rgba(0,0,0,0.6)' }}>
                          <Typography sx={{ fontWeight: 800, fontSize: 17, color: d.commodity === 'GOLD' ? '#fde047' : '#e2e8f0', mb: 0.5 }}>
                            {d.commodity === 'GOLD' ? '🟡' : '⚪'} {d.contract}
                          </Typography>
                          <Typography sx={{ display: 'block', color: '#94a3b8', mb: 0.75, fontSize: 14.5 }}>
                            Buy: {fmtDateShort(d.buy_date)} @ {fmtINR(d.buy_price)} → Sell: {fmtDateShort(d.sell_date)} @ {fmtINR(d.sell_price)} ({d.holding_days}d)
                          </Typography>
                          <Typography sx={{ fontWeight: 700, fontSize: 16.5, color: d.gross_pnl >= 0 ? '#10b981' : '#ef4444' }}>
                            Trade Booked P&amp;L: {fmtINR(d.gross_pnl, true)} ({fmtThousandsK(d.gross_pnl)} • {d.pnl_pct >= 0 ? '+' : ''}{d.pnl_pct}%)
                          </Typography>
                          <Typography sx={{ fontWeight: 700, fontSize: 16.5, color: '#38bdf8', mt: 0.25 }}>
                            Cumulative Realized P&amp;L: {fmtINR(d.runningCumulativePnl, true)}
                          </Typography>
                        </Box>
                      );
                    }}
                  />
                  <Bar dataKey="gross_pnl" name="Trade Book P&L" barSize={22} radius={[4, 4, 0, 0]} isAnimationActive={false}>
                    {tradeTrendChartData.map((entry, idx) => (
                      <Cell key={`cell-${idx}`} fill={entry.gross_pnl >= 0 ? '#10b981' : '#ef4444'} />
                    ))}
                    <LabelList dataKey="gross_pnl" content={renderBookedPnlBarLabel} />
                  </Bar>
                  <Line
                    type="monotone"
                    dataKey="runningCumulativePnl"
                    name="Cumulative Booked P&L"
                    stroke="#38bdf8"
                    strokeWidth={2.5}
                    dot={{ r: 4, fill: '#38bdf8' }}
                    isAnimationActive={false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </CardContent>
          </Card>
        </Grid>

        {/* Chart 2: Open Contracts Buy Avg vs Live LTP Comparison */}
        <Grid size={{ xs: 12, md: 5 }}>
          <Card sx={{ background: 'rgba(22,24,36,0.78)', border: '1px solid #2a2e43', borderRadius: 2.5, height: '100%' }}>
            <CardContent sx={{ p: 2.5 }}>
              <Typography sx={{ fontWeight: 700, fontSize: 23 }}>
                Open Contracts: Buy Avg vs Live LTP
              </Typography>
              <Typography color="text.secondary" sx={{ display: 'block', mb: 2, fontSize: 15 }}>
                Visual gap between your entry price and current market price per open contract
              </Typography>
              <ResponsiveContainer width="100%" height={340}>
                <BarChart data={filteredOpenPositions} barGap={22} margin={{ top: 34, right: 16, left: 14, bottom: 26 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                  <XAxis
                    dataKey="contract"
                    tick={{ fill: '#94a3b8', fontSize: 13 }}
                    tickFormatter={(v) => String(v).replace('GOLDGUINEA ', 'Au ').replace('SILVERMIC ', 'Ag ').replace(' FUT', '')}
                  />
                  <YAxis
                    tick={{ fill: '#94a3b8', fontSize: 14 }}
                    tickFormatter={(v) => fmtCompactINR(Number(v)).replace('+', '')}
                    width={78}
                  />
                  <RechartsTooltip
                    content={({ active, payload }) => {
                      if (!active || !payload || !payload.length) return null;
                      const p = payload[0].payload;
                      return (
                        <Box sx={{ bgcolor: '#161824', border: '1px solid #2a2e43', borderRadius: 2, p: 1.75 }}>
                          <Typography sx={{ fontWeight: 800, fontSize: 17, color: '#f8fafc', mb: 0.5 }}>
                            {p.contract} ({p.net_qty} Lot{p.net_qty > 1 ? 's' : ''})
                          </Typography>
                          <Typography sx={{ color: '#f59e0b', fontWeight: 600, fontSize: 16 }}>
                            Buy Avg: {fmtINR(p.buy_avg)}
                          </Typography>
                          <Typography sx={{ color: '#38bdf8', fontWeight: 600, fontSize: 16 }}>
                            Live LTP: {fmtINR(p.ltp)}
                          </Typography>
                          <Typography sx={{ color: p.unrealized_pnl >= 0 ? '#10b981' : '#ef4444', fontWeight: 700, mt: 0.5, fontSize: 16.5 }}>
                            Running Loss/P&amp;L: {fmtINR(p.unrealized_pnl, true)} ({p.unrealized_pnl_pct}%)
                          </Typography>
                        </Box>
                      );
                    }}
                  />
                  <Bar dataKey="buy_avg" name="Buy Avg Price" fill="#f59e0b" radius={[4, 4, 0, 0]} barSize={24} isAnimationActive={false}>
                    <LabelList dataKey="buy_avg" position="top" formatter={(v: any) => fmtCompactINR(Number(v)).replace('+', '')} style={{ fill: '#fde047', fontSize: 15.6, fontWeight: 700 }} />
                  </Bar>
                  <Bar dataKey="ltp" name="Live LTP" fill="#38bdf8" radius={[4, 4, 0, 0]} barSize={24} isAnimationActive={false}>
                    <LabelList dataKey="ltp" position="top" formatter={(v: any) => fmtCompactINR(Number(v)).replace('+', '')} style={{ fill: '#7dd3fc', fontSize: 15.6, fontWeight: 700 }} />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      {/* ─── SECTION 3: HISTORICAL SETTLED FUTURE TRADES & RAW EXECUTION LOG ─── */}
      <Card sx={{ background: 'rgba(22,24,36,0.78)', border: '1px solid #2a2e43', borderRadius: 2.5 }}>
        <Box sx={{ borderBottom: '1px solid #2a2e43', px: 2.5, pt: 1.5, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
          <Tabs
            value={historyTab}
            onChange={(_, v) => setHistoryTab(v)}
            sx={{
              minHeight: 44,
              '& .MuiTabs-indicator': { backgroundColor: '#eab308', height: 2.5, borderRadius: 2 },
            }}
          >
            <Tab
              icon={<AssessmentIcon sx={{ fontSize: 21, mr: 0.75 }} />}
              iconPosition="start"
              label={`Settled Future Trades — Booked Profit / Loss (${filteredSettledTrades.length})`}
              sx={{
                minHeight: 44,
                textTransform: 'none',
                fontWeight: 700,
                fontSize: 17.5,
                color: historyTab === 0 ? '#f8fafc' : '#64748b',
                '&.Mui-selected': { color: '#fde047' },
              }}
            />
            <Tab
              icon={<SwapHorizIcon sx={{ fontSize: 21, mr: 0.75 }} />}
              iconPosition="start"
              label={`All Historical Future Executions (${filteredRawTrades.length})`}
              sx={{
                minHeight: 44,
                textTransform: 'none',
                fontWeight: 700,
                fontSize: 17.5,
                color: historyTab === 1 ? '#f8fafc' : '#64748b',
                '&.Mui-selected': { color: '#fde047' },
              }}
            />
          </Tabs>

          <Typography color="text.secondary" sx={{ pb: 1, fontSize: 15 }}>
            Last Synced: {data?.updated_at || '—'}
          </Typography>
        </Box>

        <CardContent sx={{ p: 2.5 }}>
          {historyTab === 0 ? (
            <Box sx={{ overflowX: 'auto' }}>
              <Table size="small">
                <TableHead>
                  <TableRow sx={{ bgcolor: '#121420' }}>
                    {[
                      '#',
                      'Commodity',
                      'Contract',
                      'Buy Date',
                      'Sell Date',
                      'Held Days',
                      'Qty',
                      'Buy Price',
                      'Sell Price',
                      'Gross Booked P&L',
                      'Return %',
                      'Charges',
                      'Net Booked P&L',
                      'Cumulative P&L (Commodity)',
                    ].map((h, i) => (
                      <TableCell
                        key={h}
                        align={i >= 6 ? 'right' : 'left'}
                        sx={{ color: '#94a3b8', fontWeight: 700, fontSize: 15, py: 1.5, whiteSpace: 'nowrap' }}
                      >
                        {h}
                      </TableCell>
                    ))}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {filteredSettledTrades.map((t: any) => {
                    const isGold = t.commodity === 'GOLD';
                    const isWin = t.gross_pnl >= 0;
                    return (
                      <TableRow
                        key={t.id}
                        sx={{
                          '&:hover': { bgcolor: 'rgba(255,255,255,0.04)' },
                          borderLeft: `3px solid ${isWin ? '#10b981' : '#ef4444'}`,
                        }}
                      >
                        <TableCell sx={{ fontSize: 15.5, color: '#64748b', fontWeight: 600 }}>{t.id}</TableCell>
                        <TableCell>
                          <Chip
                            label={isGold ? '🟡 GOLD' : '⚪ SILVER'}
                            size="small"
                            sx={{
                              bgcolor: isGold ? 'rgba(234,179,8,0.15)' : 'rgba(148,163,184,0.15)',
                              color: isGold ? '#fde047' : '#e2e8f0',
                              fontWeight: 800,
                              fontSize: 13.5,
                              height: 27,
                            }}
                          />
                        </TableCell>
                        <TableCell sx={{ fontWeight: 700, fontSize: 16.5, color: '#f8fafc' }}>
                          {t.contract}
                          <Typography sx={{ display: 'block', color: '#64748b', fontSize: 13 }}>
                            {t.sub_type} • Exp: {fmtDateShort(t.expiry_date)}
                          </Typography>
                        </TableCell>
                        <TableCell sx={{ fontSize: 15.5 }}>{fmtDateShort(t.buy_date)}</TableCell>
                        <TableCell sx={{ fontSize: 15.5 }}>{fmtDateShort(t.sell_date)}</TableCell>
                        <TableCell sx={{ fontSize: 15.5, color: '#f59e0b', fontWeight: 600 }}>{t.holding_days}d</TableCell>
                        <TableCell align="right" sx={{ fontSize: 16.5, fontWeight: 700 }}>{t.qty}</TableCell>
                        <TableCell align="right" sx={{ fontSize: 16.5 }}>{fmtINR(t.buy_price)}</TableCell>
                        <TableCell align="right" sx={{ fontSize: 16.5 }}>{fmtINR(t.sell_price)}</TableCell>
                        <TableCell
                          align="right"
                          sx={{
                            fontWeight: 800,
                            fontSize: 17,
                            color: isWin ? '#10b981' : '#ef4444',
                          }}
                        >
                          {fmtINR(t.gross_pnl, true)}
                        </TableCell>
                        <TableCell align="right">
                          <Chip
                            label={`${isWin ? '+' : ''}${t.pnl_pct.toFixed(2)}%`}
                            size="small"
                            sx={{
                              bgcolor: isWin ? 'rgba(16,185,129,0.15)' : 'rgba(239,68,68,0.15)',
                              color: isWin ? '#10b981' : '#ef4444',
                              fontWeight: 700,
                              fontSize: 14.5,
                              height: 27,
                            }}
                          />
                        </TableCell>
                        <TableCell align="right" sx={{ fontSize: 15.5, color: '#94a3b8' }}>
                          {fmtINR(t.charges)}
                        </TableCell>
                        <TableCell
                          align="right"
                          sx={{
                            fontWeight: 700,
                            fontSize: 16.5,
                            color: t.net_pnl >= 0 ? '#10b981' : '#ef4444',
                          }}
                        >
                          {fmtINR(t.net_pnl, true)}
                        </TableCell>
                        <TableCell
                          align="right"
                          sx={{
                            fontWeight: 700,
                            fontSize: 16.5,
                            color: t.commodity_cumulative_pnl >= 0 ? '#38bdf8' : '#f43f5e',
                          }}
                        >
                          {fmtINR(t.commodity_cumulative_pnl, true)}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </Box>
          ) : (
            <Box sx={{ overflowX: 'auto' }}>
              <Table size="small">
                <TableHead>
                  <TableRow sx={{ bgcolor: '#121420' }}>
                    {['Trade Date & Time', 'Commodity', 'Contract', 'Expiry', 'Side', 'Qty', 'Traded Price', 'Contract Value', 'Charges'].map((h, i) => (
                      <TableCell
                        key={h}
                        align={i >= 5 ? 'right' : 'left'}
                        sx={{ color: '#94a3b8', fontWeight: 700, fontSize: 15, py: 1.5 }}
                      >
                        {h}
                      </TableCell>
                    ))}
                  </TableRow>
                </TableHead>
                <TableBody>
                  {filteredRawTrades.map((tr: any, idx: number) => {
                    const isGold = tr.commodity === 'GOLD';
                    const isBuy = tr.transaction_type === 'BUY';
                    return (
                      <TableRow key={`${tr.order_id}-${idx}`} sx={{ '&:hover': { bgcolor: 'rgba(255,255,255,0.04)' } }}>
                        <TableCell sx={{ fontSize: 15.5 }}>{tr.trade_date}</TableCell>
                        <TableCell>
                          <Chip
                            label={isGold ? '🟡 GOLD' : '⚪ SILVER'}
                            size="small"
                            sx={{
                              bgcolor: isGold ? 'rgba(234,179,8,0.15)' : 'rgba(148,163,184,0.15)',
                              color: isGold ? '#fde047' : '#e2e8f0',
                              fontWeight: 800,
                              fontSize: 13.5,
                              height: 27,
                            }}
                          />
                        </TableCell>
                        <TableCell sx={{ fontWeight: 700, fontSize: 16.5 }}>{tr.contract}</TableCell>
                        <TableCell sx={{ fontSize: 15.5 }}>{fmtDateShort(tr.expiry_date)}</TableCell>
                        <TableCell>
                          <Chip
                            label={tr.transaction_type}
                            size="small"
                            sx={{
                              bgcolor: isBuy ? 'rgba(16,185,129,0.16)' : 'rgba(239,68,68,0.16)',
                              color: isBuy ? '#10b981' : '#ef4444',
                              fontWeight: 800,
                              fontSize: 13.5,
                              height: 27,
                            }}
                          />
                        </TableCell>
                        <TableCell align="right" sx={{ fontWeight: 700, fontSize: 16.5 }}>{tr.qty}</TableCell>
                        <TableCell align="right" sx={{ fontSize: 16.5 }}>{fmtINR(tr.price)}</TableCell>
                        <TableCell align="right" sx={{ fontSize: 16.5 }}>{fmtINR(tr.value)}</TableCell>
                        <TableCell align="right" sx={{ fontSize: 15.5, color: '#94a3b8' }}>{fmtINR(tr.charges)}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </Box>
          )}
        </CardContent>
      </Card>
    </Box>
  );
};

export default Commodity;
