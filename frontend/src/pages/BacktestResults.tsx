import React, { useState, useEffect, useMemo, useCallback } from 'react';
import axios from 'axios';
import {
  Box,
  Typography,
  Card,
  CardContent,
  Grid,
  Button,
  Chip,
  TextField,
  CircularProgress,
  Alert,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tabs,
  Tab,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Divider,
} from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import DownloadIcon from '@mui/icons-material/Download';
import ScienceIcon from '@mui/icons-material/Science';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import CompareArrowsIcon from '@mui/icons-material/CompareArrows';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import ReceiptLongIcon from '@mui/icons-material/ReceiptLong';
import LayersIcon from '@mui/icons-material/Layers';
import {
  ResponsiveContainer,
  ComposedChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip as RechartsTooltip,
  Legend,
  ReferenceLine,
} from 'recharts';

interface BacktestResultsProps {
  scrip: string;
  onBack: () => void;
  scripList?: string[];
  onSelectScrip?: (scrip: string) => void;
}

const DEFAULT_PARAMS = {
  startDate: '2025-01-01',
  trancheAmount: 25000,
  dipPct: 5,
  targetPct: 5,
  maxTranches: 5,
  dmaPeriod: 50,
};

const fmtInr = (v: number | null | undefined, signed = false, decimals = 0): string => {
  if (v == null || isNaN(Number(v))) return '—';
  const num = Number(v);
  const absStr = Math.abs(num).toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  if (signed) {
    if (Math.abs(num) < 0.005) return '₹0';
    return `${num > 0 ? '+' : '-'}₹${absStr}`;
  }
  return `${num < 0 ? '-' : ''}₹${absStr}`;
};

const fmtPct = (v: number | null | undefined): string => {
  if (v == null || isNaN(Number(v))) return '—';
  const n = Number(v);
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
};

const fmtDate = (d: string | null | undefined): string => {
  if (!d) return '—';
  const parts = String(d).slice(0, 10).split('-');
  if (parts.length === 3) return `${parts[2]}/${parts[1]}/${parts[0]}`;
  return d;
};

const fmtShortDate = (d: string | null | undefined): string => {
  if (!d) return '';
  const parts = String(d).slice(0, 10).split('-');
  if (parts.length === 3) return `${parts[2]}/${parts[1]}/${parts[0].slice(2)}`;
  return d;
};

const BacktestResults: React.FC<BacktestResultsProps> = ({
  scrip,
  onBack,
  scripList,
  onSelectScrip,
}) => {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string>('');

  // Editable parameter state
  const [startDate, setStartDate] = useState<string>(DEFAULT_PARAMS.startDate);
  const [trancheAmount, setTrancheAmount] = useState<number>(DEFAULT_PARAMS.trancheAmount);
  const [dipPct, setDipPct] = useState<number>(DEFAULT_PARAMS.dipPct);
  const [targetPct, setTargetPct] = useState<number>(DEFAULT_PARAMS.targetPct);
  const [maxTranches, setMaxTranches] = useState<number>(DEFAULT_PARAMS.maxTranches);
  const [dmaPeriod, setDmaPeriod] = useState<number>(DEFAULT_PARAMS.dmaPeriod);

  // View controls
  const [chartTab, setChartTab] = useState<0 | 1>(0);
  const [tradeFilter, setTradeFilter] = useState<'ALL' | 'BUY' | 'SELL'>('ALL');
  const [newestFirst, setNewestFirst] = useState<boolean>(false);

  const runSimulation = useCallback(
    async (overrideParams?: typeof DEFAULT_PARAMS) => {
      if (!scrip) return;
      const p = overrideParams || {
        startDate,
        trancheAmount,
        dipPct,
        targetPct,
        maxTranches,
        dmaPeriod,
      };
      try {
        setLoading(true);
        setError('');
        const res = await axios.get(`/api/backtest/${encodeURIComponent(scrip)}`, {
          params: {
            start_date: p.startDate,
            tranche_amount: p.trancheAmount,
            dip_pct: p.dipPct,
            target_pct: p.targetPct,
            max_tranches: p.maxTranches,
            dma_period: p.dmaPeriod,
          },
        });
        setData(res.data);
      } catch (err: any) {
        const msg = err?.response?.data?.detail || `Failed to run backtest for ${scrip}.`;
        setError(msg);
      } finally {
        setLoading(false);
      }
    },
    [scrip, startDate, trancheAmount, dipPct, targetPct, maxTranches, dmaPeriod]
  );

  // Run automatically on initial mount and whenever selected stock changes
  useEffect(() => {
    runSimulation();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scrip]);

  const handleResetDefaults = () => {
    setStartDate(DEFAULT_PARAMS.startDate);
    setTrancheAmount(DEFAULT_PARAMS.trancheAmount);
    setDipPct(DEFAULT_PARAMS.dipPct);
    setTargetPct(DEFAULT_PARAMS.targetPct);
    setMaxTranches(DEFAULT_PARAMS.maxTranches);
    setDmaPeriod(DEFAULT_PARAMS.dmaPeriod);
    runSimulation(DEFAULT_PARAMS);
  };

  const filteredTrades = useMemo(() => {
    const raw: any[] = data?.trades || [];
    const list = tradeFilter === 'ALL' ? raw : raw.filter((t) => t.action === tradeFilter);
    return newestFirst ? [...list].reverse() : list;
  }, [data, tradeFilter, newestFirst]);

  const handleExportCsv = () => {
    const rows: any[] = data?.trades || [];
    if (!rows.length) return;
    const headers = [
      'Seq',
      'Date',
      'Action',
      'Tranche #',
      'Price (INR)',
      'Quantity',
      'Value (INR)',
      'Buy Date (for Sell)',
      'Buy Price (for Sell)',
      'Days Held',
      'Realized P&L (INR)',
      'Return %',
      'Open Tranches After',
      'Trigger Reason',
    ];
    const csvLines = [
      headers.join(','),
      ...rows.map((r) =>
        [
          r.id,
          r.date,
          r.action,
          r.tranche_num,
          r.price,
          r.qty,
          r.value,
          r.buy_date || '',
          r.buy_price ?? '',
          r.days_held ?? '',
          r.realized_pnl ?? '',
          r.return_pct ?? '',
          r.open_tranches_after,
          `"${String(r.reason || '').replace(/"/g, '""')}"`,
        ].join(',')
      ),
    ];
    const blob = new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `Backtest_${data?.display_name || scrip}_${startDate}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  };

  // Custom dot renderer for Backtest Price Line: Buy = Green circle, Sell = Coral circle
  const renderSignalDot = (props: any) => {
    const { cx, cy, payload, index } = props;
    if (cx == null || cy == null || !payload) return <g key={`empty-${index}`} />;
    if (payload.buy_price != null) {
      return (
        <g key={`bt-buy-${payload.date}`}>
          <circle cx={cx} cy={cy} r={6} fill="#10b981" stroke="#ffffff" strokeWidth={1.8} />
        </g>
      );
    }
    if (payload.sell_price != null) {
      return (
        <g key={`bt-sell-${payload.date}`}>
          <circle cx={cx} cy={cy} r={6} fill="#f43f5e" stroke="#ffffff" strokeWidth={1.8} />
        </g>
      );
    }
    return <g key={`none-${index}`} />;
  };

  // Custom dot renderer for Actual Trades Price Line: Actual Buy = Green circle, Actual Sell = Coral circle
  const renderActualDot = (props: any) => {
    const { cx, cy, payload, index } = props;
    if (cx == null || cy == null || !payload) return <g key={`act-empty-${index}`} />;
    const hasBuy = (payload.actual_buy_qty || 0) > 0;
    const hasSell = (payload.actual_sell_qty || 0) > 0;
    if (!hasBuy && !hasSell) return <g key={`act-none-${index}`} />;

    if (hasBuy && hasSell) {
      return (
        <g key={`act-both-${payload.date}`}>
          <circle cx={cx} cy={cy - 6} r={5.5} fill="#10b981" stroke="#ffffff" strokeWidth={1.6} />
          <circle cx={cx} cy={cy + 6} r={5.5} fill="#f43f5e" stroke="#ffffff" strokeWidth={1.6} />
        </g>
      );
    }
    if (hasBuy) {
      return (
        <g key={`act-buy-${payload.date}`}>
          <circle cx={cx} cy={cy} r={6} fill="#10b981" stroke="#ffffff" strokeWidth={1.8} />
        </g>
      );
    }
    return (
      <g key={`act-sell-${payload.date}`}>
        <circle cx={cx} cy={cy} r={6} fill="#f43f5e" stroke="#ffffff" strokeWidth={1.8} />
      </g>
    );
  };

  const sum = data?.summary;
  const bm = data?.benchmark;
  const av = data?.actual_variance;
  const openTranches: any[] = data?.open_tranches || [];
  const priceSeries: any[] = data?.price_series || [];

  return (
    <Box className="fade-in">
      {/* Top Navigation & Header */}
      <Box sx={{ mb: 2.5, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 2 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
          <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ textTransform: 'none' }}>
            Back to {scrip}
          </Button>
          <Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, flexWrap: 'wrap' }}>
              <ScienceIcon sx={{ color: '#a78bfa', fontSize: 26 }} />
              <Typography variant="h5" sx={{ fontWeight: 800 }}>
                BackTesting: {data?.display_name || scrip}
              </Typography>
              {data?.yahoo_ticker && (
                <Chip
                  label={data.yahoo_ticker}
                  size="small"
                  sx={{ bgcolor: 'rgba(56, 189, 248, 0.14)', color: '#38bdf8', fontWeight: 700, fontSize: 11.5 }}
                />
              )}
              <Chip
                label="LIFO Grid / Dip-Buying Strategy"
                size="small"
                sx={{ bgcolor: 'rgba(167, 139, 250, 0.16)', color: '#c4b5fd', fontWeight: 700, fontSize: 11.5 }}
              />
            </Box>
            <Typography variant="caption" color="text.secondary">
              Daily Close simulation • Entry: Close &lt; {dmaPeriod}-DMA • Dip Buy: -{dipPct}% (max {maxTranches} tranches) • LIFO Profit Target: +{targetPct}%
            </Typography>
          </Box>
        </Box>

        {scripList && scripList.length > 0 && onSelectScrip && (
          <FormControl size="small" sx={{ minWidth: 220 }}>
            <InputLabel id="bt-stock-select-label">Switch Stock</InputLabel>
            <Select
              labelId="bt-stock-select-label"
              value={scrip}
              label="Switch Stock"
              onChange={(e) => onSelectScrip(e.target.value as string)}
              sx={{ borderRadius: 2 }}
            >
              {scripList.map((s) => (
                <MenuItem key={s} value={s}>
                  {s}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        )}
      </Box>

      {/* Interactive Parameter Tweaks Card */}
      <Card sx={{ background: 'rgba(22, 24, 36, 0.85)', border: '1px solid #2a2e43', borderRadius: 2, mb: 2.5 }}>
        <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
          <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 1.5 }}>
            <TextField
              label="Start Date"
              type="date"
              size="small"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              slotProps={{ inputLabel: { shrink: true } }}
              sx={{ width: 155 }}
            />
            <TextField
              label="Tranche Size (₹)"
              type="number"
              size="small"
              value={trancheAmount}
              onChange={(e) => setTrancheAmount(Math.max(1000, Number(e.target.value) || 0))}
              slotProps={{ htmlInput: { step: 5000, min: 1000 } }}
              sx={{ width: 145 }}
            />
            <TextField
              label="Dip Trigger (%)"
              type="number"
              size="small"
              value={dipPct}
              onChange={(e) => setDipPct(Math.max(0.5, Number(e.target.value) || 0.5))}
              slotProps={{ htmlInput: { step: 0.5, min: 0.5, max: 50 } }}
              sx={{ width: 125 }}
            />
            <TextField
              label="Profit Target (%)"
              type="number"
              size="small"
              value={targetPct}
              onChange={(e) => setTargetPct(Math.max(0.5, Number(e.target.value) || 0.5))}
              slotProps={{ htmlInput: { step: 0.5, min: 0.5, max: 100 } }}
              sx={{ width: 135 }}
            />
            <TextField
              label="Max Tranches"
              type="number"
              size="small"
              value={maxTranches}
              onChange={(e) => setMaxTranches(Math.max(1, Math.min(25, Math.round(Number(e.target.value) || 1))))}
              slotProps={{ htmlInput: { step: 1, min: 1, max: 25 } }}
              sx={{ width: 120 }}
            />
            <TextField
              label="DMA Period"
              type="number"
              size="small"
              value={dmaPeriod}
              onChange={(e) => setDmaPeriod(Math.max(5, Math.min(250, Math.round(Number(e.target.value) || 50))))}
              slotProps={{ htmlInput: { step: 5, min: 5, max: 250 } }}
              sx={{ width: 110 }}
            />

            <Box sx={{ display: 'flex', gap: 1, ml: 'auto' }}>
              <Button
                variant="contained"
                size="small"
                startIcon={loading ? <CircularProgress size={16} color="inherit" /> : <PlayArrowIcon />}
                onClick={() => runSimulation()}
                disabled={loading}
                sx={{ fontWeight: 700, px: 2, borderRadius: 1.5 }}
              >
                Re-run
              </Button>
              <Button
                variant="outlined"
                size="small"
                startIcon={<RestartAltIcon />}
                onClick={handleResetDefaults}
                disabled={loading}
                sx={{ borderColor: '#2a2e43', color: '#cbd5e1', borderRadius: 1.5 }}
              >
                Defaults
              </Button>
            </Box>
          </Box>
        </CardContent>
      </Card>

      {error && (
        <Alert severity="error" sx={{ mb: 2.5 }}>
          {error}
        </Alert>
      )}

      {loading && !data ? (
        <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: 360, gap: 2 }}>
          <CircularProgress />
          <Typography color="text.secondary">Fetching daily closing prices &amp; running LIFO Grid simulation for {scrip}...</Typography>
        </Box>
      ) : data && sum && bm ? (
        <>
          {/* Core Summary Cards (2 crisp rows of 4 cards = 8 KPIs) */}
          <Grid container spacing={2} sx={{ mb: 2.5 }}>
            {[
              {
                label: 'Total Buy / Sell Orders',
                value: `${sum.total_buy_orders}B / ${sum.total_sell_orders}S`,
                sub:
                  sum.open_tranches_count > 0
                    ? `${sum.open_tranches_count} open tranche${sum.open_tranches_count > 1 ? 's' : ''} held today`
                    : 'All tranches fully exited (0 open)',
                color: '#38bdf8',
              },
              {
                label: 'Realized Profit',
                value: fmtInr(sum.realized_profit, true),
                sub: `${sum.total_sell_orders} profitable exits • ${fmtPct(sum.realized_return_on_max_capital_pct)} on max cap`,
                color: sum.realized_profit >= 0 ? '#10b981' : '#ef4444',
              },
              {
                label: 'Unrealized P&L (Open)',
                value: sum.open_tranches_count > 0 ? fmtInr(sum.unrealized_pnl, true) : '₹0',
                sub:
                  sum.open_tranches_count > 0
                    ? `MV: ${fmtInr(sum.open_market_value)} vs Cost: ${fmtInr(sum.open_cost)}`
                    : 'No active exposure at end date',
                color: sum.open_tranches_count === 0 ? '#94a3b8' : sum.unrealized_pnl >= 0 ? '#10b981' : '#ef4444',
              },
              {
                label: 'Total Net P&L',
                value: fmtInr(sum.total_net_pnl, true),
                sub: `Return on Max Capital: ${fmtPct(sum.return_on_max_capital_pct)}`,
                color: sum.total_net_pnl >= 0 ? '#10b981' : '#ef4444',
              },
              {
                label: 'Max Capital Deployed',
                value: fmtInr(sum.max_capital_deployed),
                sub: `Peak ${sum.max_open_tranches} / ${data.params.max_tranches} tranches (Cap limit: ${fmtInr(data.params.max_tranches * data.params.tranche_amount)})`,
                color: '#a78bfa',
              },
              {
                label: 'Holding Duration',
                value: sum.avg_holding_days != null ? `${sum.avg_holding_days}d avg` : '—',
                sub: `Active ${sum.active_trading_days}/${sum.total_trading_days} trading days (${sum.capital_utilization_pct}% • ${sum.active_calendar_days} cal days)`,
                color: '#f59e0b',
              },
              {
                label: 'XIRR (Annualized)',
                value: sum.xirr_pct != null ? fmtPct(sum.xirr_pct) : '—',
                sub: 'Cash-flow weighted annualized return',
                color: sum.xirr_pct == null ? '#94a3b8' : sum.xirr_pct >= 0 ? '#10b981' : '#ef4444',
              },
              {
                label: 'Max Drawdown',
                value: `${sum.max_drawdown_pct.toFixed(2)}%`,
                sub: sum.max_drawdown_date
                  ? `${fmtInr(sum.max_drawdown_amount, true)} peak-to-trough on ${fmtDate(sum.max_drawdown_date)}`
                  : 'No drawdown recorded',
                color: sum.max_drawdown_pct < -15 ? '#ef4444' : '#f59e0b',
              },
            ].map((card) => (
              <Grid size={{ xs: 12, sm: 6, lg: 3 }} key={card.label}>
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

          {/* Buy-and-Hold Benchmark Comparison Card */}
          <Card
            sx={{
              background: 'rgba(22, 24, 36, 0.85)',
              border: bm.strategy_beats_bh ? '1px solid rgba(16, 185, 129, 0.45)' : '1px solid rgba(245, 158, 11, 0.45)',
              borderRadius: 2,
              mb: 2.5,
            }}
          >
            <CardContent sx={{ p: 2.25 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5, mb: 2 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <CompareArrowsIcon sx={{ color: '#38bdf8' }} />
                  <Box>
                    <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                      Strategy vs. Passive Buy &amp; Hold Benchmark
                    </Typography>
                    <Typography variant="caption" color="text.secondary">
                      Comparing LIFO Grid against investing the same peak capital ({fmtInr(bm.capital)}) on {fmtDate(bm.buy_date)} @ ₹{bm.buy_price.toLocaleString('en-IN')} and holding until {fmtDate(sum.last_trading_date)} @ ₹{bm.last_price.toLocaleString('en-IN')}
                    </Typography>
                  </Box>
                </Box>
                <Chip
                  icon={bm.strategy_beats_bh ? <TrendingUpIcon /> : <TrendingDownIcon />}
                  label={
                    bm.strategy_beats_bh
                      ? `LIFO Grid Beat Buy & Hold by ${fmtInr(bm.alpha_pnl, true)} (${fmtPct(bm.alpha_return_pct)})`
                      : `LIFO Grid Trailed Buy & Hold by ${fmtInr(bm.alpha_pnl, true)} (${fmtPct(bm.alpha_return_pct)})`
                  }
                  sx={{
                    fontWeight: 800,
                    fontSize: 12.5,
                    px: 0.5,
                    bgcolor: bm.strategy_beats_bh ? 'rgba(16, 185, 129, 0.16)' : 'rgba(239, 68, 68, 0.16)',
                    color: bm.strategy_beats_bh ? '#10b981' : '#f87171',
                    border: bm.strategy_beats_bh ? '1px solid rgba(16, 185, 129, 0.4)' : '1px solid rgba(239, 68, 68, 0.4)',
                  }}
                />
              </Box>

              <Grid container spacing={2}>
                <Grid size={{ xs: 12, md: 6 }}>
                  <Box sx={{ p: 1.75, borderRadius: 2, bgcolor: 'rgba(15, 23, 42, 0.7)', border: '1px solid #2a2e43' }}>
                    <Typography variant="caption" sx={{ color: '#38bdf8', fontWeight: 800, textTransform: 'uppercase', letterSpacing: 0.8 }}>
                      LIFO Grid Strategy (Active)
                    </Typography>
                    <Grid container spacing={1.5} sx={{ mt: 0.75 }}>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">Net P&amp;L</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: sum.total_net_pnl >= 0 ? '#10b981' : '#ef4444' }}>
                          {fmtInr(sum.total_net_pnl, true)}
                        </Typography>
                      </Grid>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">Return %</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: sum.return_on_max_capital_pct >= 0 ? '#10b981' : '#ef4444' }}>
                          {fmtPct(sum.return_on_max_capital_pct)}
                        </Typography>
                      </Grid>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">XIRR</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: (sum.xirr_pct ?? 0) >= 0 ? '#10b981' : '#ef4444' }}>
                          {sum.xirr_pct != null ? fmtPct(sum.xirr_pct) : '—'}
                        </Typography>
                      </Grid>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">Max DD</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: '#f59e0b' }}>
                          {sum.max_drawdown_pct.toFixed(2)}%
                        </Typography>
                      </Grid>
                    </Grid>
                  </Box>
                </Grid>

                <Grid size={{ xs: 12, md: 6 }}>
                  <Box sx={{ p: 1.75, borderRadius: 2, bgcolor: 'rgba(15, 23, 42, 0.7)', border: '1px solid #2a2e43' }}>
                    <Typography variant="caption" sx={{ color: '#c4b5fd', fontWeight: 800, textTransform: 'uppercase', letterSpacing: 0.8 }}>
                      Buy &amp; Hold Benchmark (Passive • {bm.shares} shares)
                    </Typography>
                    <Grid container spacing={1.5} sx={{ mt: 0.75 }}>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">Net P&amp;L</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: bm.pnl >= 0 ? '#10b981' : '#ef4444' }}>
                          {fmtInr(bm.pnl, true)}
                        </Typography>
                      </Grid>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">Return %</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: bm.return_pct >= 0 ? '#10b981' : '#ef4444' }}>
                          {fmtPct(bm.return_pct)}
                        </Typography>
                      </Grid>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">CAGR</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: bm.cagr_pct >= 0 ? '#10b981' : '#ef4444' }}>
                          {fmtPct(bm.cagr_pct)}
                        </Typography>
                      </Grid>
                      <Grid size={{ xs: 3 }}>
                        <Typography variant="caption" color="text.secondary">Max DD</Typography>
                        <Typography sx={{ fontWeight: 800, fontSize: 15, color: '#f59e0b' }}>
                          {bm.max_drawdown_pct.toFixed(2)}%
                        </Typography>
                      </Grid>
                    </Grid>
                  </Box>
                </Grid>
              </Grid>
            </CardContent>
          </Card>

          {/* Interactive Chart Card */}
          <Card sx={{ background: 'rgba(22, 24, 36, 0.85)', border: '1px solid #2a2e43', borderRadius: 2, mb: 2.5 }}>
            <CardContent sx={{ p: 2.5 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5, mb: 1.5 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <ShowChartIcon sx={{ color: '#38bdf8' }} />
                  <Box>
                    <Typography variant="subtitle1" sx={{ fontWeight: 700, lineHeight: 1.25 }}>
                      {chartTab === 0
                        ? `Backtested Close Price, ${data.params.dma_period}-DMA & Buy/Sell Signals`
                        : 'Cumulative P&L: LIFO Grid Strategy vs. Buy & Hold'}
                    </Typography>
                    {chartTab === 0 && (
                      <Typography variant="caption" color="text.secondary" sx={{ fontSize: 11.5 }}>
                        Hover synced with Actual Trades Daily Trend chart below
                      </Typography>
                    )}
                  </Box>
                </Box>

                <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
                  {chartTab === 0 && (
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, fontSize: 12 }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                        <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: '#10b981', border: '1.5px solid #fff' }} />
                        <span style={{ color: '#cbd5e1', fontWeight: 600 }}>Buy Signal ({sum.total_buy_orders})</span>
                      </Box>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                        <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: '#f43f5e', border: '1.5px solid #fff' }} />
                        <span style={{ color: '#cbd5e1', fontWeight: 600 }}>Sell Target ({sum.total_sell_orders})</span>
                      </Box>
                    </Box>
                  )}
                  <Tabs
                    value={chartTab}
                    onChange={(_, v) => setChartTab(v)}
                    sx={{ minHeight: 34, '& .MuiTabs-indicator': { backgroundColor: '#2962ff' } }}
                  >
                    <Tab label="Price & Signals" sx={{ minHeight: 34, py: 0.5, fontSize: 13, fontWeight: 700, textTransform: 'none' }} />
                    <Tab label="P&L vs Benchmark" sx={{ minHeight: 34, py: 0.5, fontSize: 13, fontWeight: 700, textTransform: 'none' }} />
                  </Tabs>
                </Box>
              </Box>

              <Box sx={{ height: 340, width: '100%' }}>
                <ResponsiveContainer width="100%" height="100%">
                  {chartTab === 0 ? (
                    <ComposedChart
                      data={priceSeries}
                      syncId="backtest-vs-actual"
                      margin={{ top: 14, right: 20, left: 10, bottom: 10 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                      <XAxis
                        dataKey="date"
                        tickFormatter={fmtShortDate}
                        tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                        minTickGap={35}
                      />
                      <YAxis
                        domain={['auto', 'auto']}
                        tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                        tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`}
                        width={76}
                      />
                      <RechartsTooltip
                        content={({ active, payload }) => {
                          if (!active || !payload || !payload.length) return null;
                          const pt = payload[0].payload;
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
                                {fmtDate(pt.date)}
                              </Typography>
                              <Typography sx={{ fontSize: 12.5, color: '#38bdf8', fontWeight: 700 }}>
                                Close: ₹{Number(pt.close).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                              </Typography>
                              {pt.dma50 != null && (
                                <Typography sx={{ fontSize: 12.5, color: '#f59e0b' }}>
                                  {data.params.dma_period}-DMA: ₹{Number(pt.dma50).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                </Typography>
                              )}
                              <Typography sx={{ fontSize: 12, color: '#94a3b8', mt: 0.4 }}>
                                Backtest Open Tranches: <strong>{pt.open_tranches}</strong> ({fmtInr(pt.capital_deployed)})
                              </Typography>
                              {pt.buy_price != null && (
                                <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                  <Typography sx={{ fontSize: 12.5, fontWeight: 800, color: '#10b981' }}>
                                    ▲ BUY Tranche #{pt.buy_tranche} @ ₹{Number(pt.buy_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                  </Typography>
                                </Box>
                              )}
                              {pt.sell_price != null && (
                                <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                  <Typography sx={{ fontSize: 12.5, fontWeight: 800, color: '#f43f5e' }}>
                                    ▼ SELL Tranche #{pt.sell_tranche} @ ₹{Number(pt.sell_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                  </Typography>
                                  <Typography sx={{ fontSize: 12, fontWeight: 700, color: '#10b981' }}>
                                    Booked Profit: {fmtInr(pt.sell_pnl, true, 2)}
                                  </Typography>
                                </Box>
                              )}
                              {(pt.actual_buy_qty > 0 || pt.actual_sell_qty > 0) && (
                                <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                  {pt.actual_buy_qty > 0 && (
                                    <Typography sx={{ fontSize: 12, color: '#cbd5e1' }}>
                                      Actual Buy: <strong>{pt.actual_buy_qty}</strong> @ ₹{Number(pt.actual_buy_avg_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                    </Typography>
                                  )}
                                  {pt.actual_sell_qty > 0 && (
                                    <Typography sx={{ fontSize: 12, color: '#cbd5e1' }}>
                                      Actual Sell: <strong>{pt.actual_sell_qty}</strong> @ ₹{Number(pt.actual_sell_avg_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                    </Typography>
                                  )}
                                </Box>
                              )}
                            </Box>
                          );
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: 12, paddingTop: 4 }} />
                      <Line
                        type="monotone"
                        dataKey="dma50"
                        name={`${data.params.dma_period}-DMA`}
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
                        dot={renderSignalDot}
                        activeDot={{ r: 5, fill: '#38bdf8', stroke: '#fff', strokeWidth: 1.5 }}
                        isAnimationActive={false}
                      />
                    </ComposedChart>
                  ) : (
                    <ComposedChart data={priceSeries} margin={{ top: 14, right: 20, left: 10, bottom: 10 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                      <XAxis
                        dataKey="date"
                        tickFormatter={fmtShortDate}
                        tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                        minTickGap={35}
                      />
                      <YAxis
                        tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                        tickFormatter={(v) => fmtInr(Number(v), true)}
                        width={84}
                      />
                      <ReferenceLine y={0} stroke="#64748b" strokeDasharray="3 3" />
                      <RechartsTooltip
                        content={({ active, payload }) => {
                          if (!active || !payload || !payload.length) return null;
                          const pt = payload[0].payload;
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
                                {fmtDate(pt.date)}
                              </Typography>
                              <Typography sx={{ fontSize: 12.5, fontWeight: 700, color: pt.strategy_pnl >= 0 ? '#10b981' : '#ef4444' }}>
                                LIFO Grid Net P&amp;L: {fmtInr(pt.strategy_pnl, true)}
                              </Typography>
                              <Typography sx={{ fontSize: 11.5, color: '#94a3b8' }}>
                                (Realized: {fmtInr(pt.realized_pnl, true)} • Unrealized: {fmtInr(pt.unrealized_pnl, true)})
                              </Typography>
                              <Divider sx={{ my: 0.6, borderColor: '#2a2e43' }} />
                              <Typography sx={{ fontSize: 12.5, fontWeight: 700, color: '#c4b5fd' }}>
                                Buy &amp; Hold P&amp;L: {fmtInr(pt.bh_pnl, true)}
                              </Typography>
                            </Box>
                          );
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: 12.5, paddingTop: 6 }} />
                      <Line
                        type="monotone"
                        dataKey="strategy_pnl"
                        name="LIFO Grid Strategy Net P&L (₹)"
                        stroke="#10b981"
                        strokeWidth={2.4}
                        dot={false}
                        isAnimationActive={false}
                      />
                      <Line
                        type="monotone"
                        dataKey="bh_pnl"
                        name="Buy & Hold Benchmark P&L (₹)"
                        stroke="#a78bfa"
                        strokeWidth={2}
                        strokeDasharray="5 4"
                        dot={false}
                        isAnimationActive={false}
                      />
                    </ComposedChart>
                  )}
                </ResponsiveContainer>
              </Box>

              {/* Actual Trades Daily Trend Chart (directly below Backtested chart for 1-to-1 variance comparison) */}
              {chartTab === 0 && (
                <>
                  <Divider sx={{ my: 2.5, borderColor: '#2a2e43' }} />

                  {/* Backtest vs Actual Variance Summary Strip */}
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5, mb: 1.5 }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                      <CompareArrowsIcon sx={{ color: '#a78bfa' }} />
                      <Box>
                        <Typography variant="subtitle1" sx={{ fontWeight: 700, lineHeight: 1.25 }}>
                          Actual Trades Daily Trend ({data.display_name} • {fmtDate(data.params.start_date)} → {fmtDate(sum.last_trading_date)})
                        </Typography>
                        <Typography variant="caption" color="text.secondary" sx={{ fontSize: 11.5 }}>
                          Your real executed Buy/Sell days aligned on the same timeline • Actual Realized P&amp;L:{' '}
                          <strong style={{ color: (av?.actual_realized_pnl ?? 0) >= 0 ? '#10b981' : '#ef4444' }}>
                            {fmtInr(av?.actual_realized_pnl ?? 0, true)}
                            {av?.actual_return_pct != null ? ` (${fmtPct(av.actual_return_pct)})` : ''}
                          </strong>{' '}
                          vs Backtest Realized:{' '}
                          <strong style={{ color: sum.realized_profit >= 0 ? '#10b981' : '#ef4444' }}>
                            {fmtInr(sum.realized_profit, true)}
                          </strong>
                        </Typography>
                      </Box>
                    </Box>

                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, fontSize: 12, flexWrap: 'wrap' }}>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                        <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: '#10b981', border: '1.5px solid #fff' }} />
                        <span style={{ color: '#cbd5e1', fontWeight: 600 }}>Actual Buy ({av?.actual_buys ?? 0})</span>
                      </Box>
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                        <Box sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: '#f43f5e', border: '1.5px solid #fff' }} />
                        <span style={{ color: '#cbd5e1', fontWeight: 600 }}>Actual Sell ({av?.actual_sells ?? 0})</span>
                      </Box>
                    </Box>
                  </Box>

                  <Box sx={{ height: 320, width: '100%' }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <ComposedChart
                        data={priceSeries}
                        syncId="backtest-vs-actual"
                        margin={{ top: 14, right: 20, left: 10, bottom: 10 }}
                      >
                        <CartesianGrid strokeDasharray="3 3" stroke="#2a2e43" />
                        <XAxis
                          dataKey="date"
                          tickFormatter={fmtShortDate}
                          tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                          minTickGap={35}
                        />
                        <YAxis
                          domain={['auto', 'auto']}
                          tick={{ fill: '#94a3b8', fontSize: 11.5 }}
                          tickFormatter={(v) => `₹${Number(v).toLocaleString('en-IN')}`}
                          width={76}
                        />
                        <RechartsTooltip
                          content={({ active, payload }) => {
                            if (!active || !payload || !payload.length) return null;
                            const pt = payload[0].payload;
                            const dmaDiffPct =
                              pt.dma50 && pt.dma50 > 0 ? ((pt.close - pt.dma50) / pt.dma50) * 100 : null;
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
                                  {fmtDate(pt.date)} (Actual)
                                </Typography>
                                <Typography sx={{ fontSize: 12.5, color: '#38bdf8', fontWeight: 700 }}>
                                  Close: ₹{Number(pt.close).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                </Typography>
                                {pt.dma50 != null && (
                                  <Typography sx={{ fontSize: 12.5, color: '#f59e0b' }}>
                                    {data.params.dma_period}-DMA: ₹{Number(pt.dma50).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                    {dmaDiffPct != null && (
                                      <span style={{ color: dmaDiffPct >= 0 ? '#10b981' : '#ef4444', marginLeft: 6, fontWeight: 700 }}>
                                        ({dmaDiffPct >= 0 ? '+' : ''}{dmaDiffPct.toFixed(1)}%)
                                      </span>
                                    )}
                                  </Typography>
                                )}
                                {pt.actual_buy_qty > 0 && (
                                  <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                    <Typography sx={{ fontSize: 12.5, fontWeight: 800, color: '#10b981' }}>
                                      ▲ Bought {pt.actual_buy_qty} sh @ ₹{Number(pt.actual_buy_avg_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                    </Typography>
                                    <Typography sx={{ fontSize: 11.5, color: '#94a3b8' }}>
                                      Value: {fmtInr(pt.actual_buy_val)}{pt.actual_buy_brokers?.length ? ` • ${pt.actual_buy_brokers.join(', ')}` : ''}
                                    </Typography>
                                  </Box>
                                )}
                                {pt.actual_sell_qty > 0 && (
                                  <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                    <Typography sx={{ fontSize: 12.5, fontWeight: 800, color: '#f43f5e' }}>
                                      ▼ Sold {pt.actual_sell_qty} sh @ ₹{Number(pt.actual_sell_avg_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                    </Typography>
                                    <Typography sx={{ fontSize: 11.5, color: '#94a3b8' }}>
                                      Value: {fmtInr(pt.actual_sell_val)}{pt.actual_sell_brokers?.length ? ` • ${pt.actual_sell_brokers.join(', ')}` : ''}
                                    </Typography>
                                  </Box>
                                )}
                                {(pt.buy_price != null || pt.sell_price != null) && (
                                  <Box sx={{ mt: 0.6, pt: 0.6, borderTop: '1px solid #2a2e43' }}>
                                    {pt.buy_price != null && (
                                      <Typography sx={{ fontSize: 11.5, color: '#94a3b8' }}>
                                        Backtest Signal: BUY T#{pt.buy_tranche} @ ₹{Number(pt.buy_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                      </Typography>
                                    )}
                                    {pt.sell_price != null && (
                                      <Typography sx={{ fontSize: 11.5, color: '#94a3b8' }}>
                                        Backtest Signal: SELL T#{pt.sell_tranche} @ ₹{Number(pt.sell_price).toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                                      </Typography>
                                    )}
                                  </Box>
                                )}
                              </Box>
                            );
                          }}
                        />
                        <Legend wrapperStyle={{ fontSize: 12, paddingTop: 4 }} />
                        <Line
                          type="monotone"
                          dataKey="dma50"
                          name={`${data.params.dma_period}-DMA`}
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
                          dot={renderActualDot}
                          activeDot={{ r: 5, fill: '#38bdf8', stroke: '#fff', strokeWidth: 1.5 }}
                          isAnimationActive={false}
                        />
                      </ComposedChart>
                    </ResponsiveContainer>
                  </Box>
                </>
              )}
            </CardContent>
          </Card>

          {/* Active Open Tranches (if any remain unsold today) */}
          {openTranches.length > 0 && (
            <Card sx={{ background: 'rgba(22, 24, 36, 0.85)', border: '1px solid #2a2e43', borderRadius: 2, mb: 2.5 }}>
              <CardContent sx={{ p: 2.25 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1.5 }}>
                  <LayersIcon sx={{ color: '#f59e0b', fontSize: 20 }} />
                  <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                    Active Open Tranches on {fmtDate(sum.last_trading_date)} ({openTranches.length} / {data.params.max_tranches})
                  </Typography>
                </Box>
                <Box sx={{ overflowX: 'auto' }}>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        {['Tranche', 'Buy Date', 'Buy Price', 'Quantity', 'Cost', 'Current Value', 'Unrealized P&L', 'Days Held', `Next +${data.params.target_pct}% Target`, `Next -${data.params.dip_pct}% Dip`].map((h) => (
                          <TableCell
                            key={h}
                            align={['Buy Price', 'Quantity', 'Cost', 'Current Value', 'Unrealized P&L', 'Days Held'].includes(h) || h.startsWith('Next') ? 'right' : 'left'}
                            sx={{ bgcolor: '#161824', color: 'text.secondary', fontWeight: 700, fontSize: 12, whiteSpace: 'nowrap' }}
                          >
                            {h}
                          </TableCell>
                        ))}
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {openTranches.map((ot) => {
                        const isTop = ot.tranche_num === openTranches[openTranches.length - 1].tranche_num;
                        return (
                          <TableRow key={ot.tranche_num} hover sx={{ bgcolor: isTop ? 'rgba(41, 98, 255, 0.07)' : 'transparent' }}>
                            <TableCell sx={{ fontWeight: 700, fontSize: 13 }}>
                              T#{ot.tranche_num}
                              {isTop && (
                                <Chip
                                  label="LIFO Ref"
                                  size="small"
                                  sx={{ ml: 0.75, height: 18, fontSize: 10, fontWeight: 700, bgcolor: 'rgba(41,98,255,0.22)', color: '#60a5fa' }}
                                />
                              )}
                            </TableCell>
                            <TableCell sx={{ fontSize: 13 }}>{fmtDate(ot.buy_date)}</TableCell>
                            <TableCell align="right" sx={{ fontSize: 13 }}>₹{ot.buy_price.toLocaleString('en-IN', { minimumFractionDigits: 2 })}</TableCell>
                            <TableCell align="right" sx={{ fontSize: 13 }}>{ot.qty.toFixed(4)}</TableCell>
                            <TableCell align="right" sx={{ fontSize: 13 }}>{fmtInr(ot.cost)}</TableCell>
                            <TableCell align="right" sx={{ fontSize: 13, fontWeight: 600 }}>{fmtInr(ot.current_value)}</TableCell>
                            <TableCell align="right" sx={{ fontSize: 13, fontWeight: 700, color: ot.unrealized_pnl >= 0 ? '#10b981' : '#ef4444' }}>
                              {fmtInr(ot.unrealized_pnl, true)} ({fmtPct(ot.unrealized_pct)})
                            </TableCell>
                            <TableCell align="right" sx={{ fontSize: 13 }}>{ot.days_held}d</TableCell>
                            <TableCell align="right" sx={{ fontSize: 13, color: '#10b981', fontWeight: 600 }}>
                              ₹{ot.next_target_price.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                            </TableCell>
                            <TableCell align="right" sx={{ fontSize: 13, color: '#f59e0b', fontWeight: 600 }}>
                              ₹{ot.next_dip_price.toLocaleString('en-IN', { minimumFractionDigits: 2 })}
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </Box>
              </CardContent>
            </Card>
          )}

          {/* Trade Ledger Table */}
          <Card sx={{ background: 'rgba(22, 24, 36, 0.85)', border: '1px solid #2a2e43', borderRadius: 2 }}>
            <CardContent sx={{ p: 2.25 }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 1.5, mb: 1.5 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <ReceiptLongIcon sx={{ color: '#38bdf8' }} />
                  <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                    Trade Ledger ({filteredTrades.length} events)
                  </Typography>
                </Box>

                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                  {(
                    [
                      { id: 'ALL', label: `All (${(data.trades || []).length})` },
                      { id: 'BUY', label: `Buys (${sum.total_buy_orders})` },
                      { id: 'SELL', label: `Sells (${sum.total_sell_orders})` },
                    ] as const
                  ).map((f) => (
                    <Chip
                      key={f.id}
                      label={f.label}
                      size="small"
                      clickable
                      onClick={() => setTradeFilter(f.id)}
                      sx={{
                        height: 24,
                        fontSize: 11.5,
                        fontWeight: 700,
                        bgcolor: tradeFilter === f.id ? '#2962ff' : 'rgba(255,255,255,0.05)',
                        color: tradeFilter === f.id ? '#fff' : '#94a3b8',
                      }}
                    />
                  ))}

                  <Chip
                    label={newestFirst ? 'Newest First' : 'Chronological'}
                    size="small"
                    clickable
                    onClick={() => setNewestFirst((v) => !v)}
                    sx={{
                      height: 24,
                      fontSize: 11.5,
                      fontWeight: 700,
                      bgcolor: 'rgba(255,255,255,0.05)',
                      color: '#cbd5e1',
                      border: '1px solid #2a2e43',
                    }}
                  />

                  <Button
                    variant="outlined"
                    size="small"
                    startIcon={<DownloadIcon />}
                    onClick={handleExportCsv}
                    disabled={(data.trades || []).length === 0}
                    sx={{ height: 28, fontSize: 12 }}
                  >
                    Export CSV
                  </Button>
                </Box>
              </Box>

              <Box sx={{ maxHeight: 460, overflowY: 'auto', overflowX: 'auto' }}>
                <Table size="small" stickyHeader>
                  <TableHead>
                    <TableRow>
                      {['#', 'Date', 'Action', 'Tranche #', 'Price', 'Quantity', 'Value', 'Days Held', 'Realized P&L', 'Trigger'].map((h) => (
                        <TableCell
                          key={h}
                          align={['Price', 'Quantity', 'Value', 'Days Held', 'Realized P&L'].includes(h) ? 'right' : 'left'}
                          sx={{ bgcolor: '#161824', color: 'text.secondary', fontWeight: 700, fontSize: 12, whiteSpace: 'nowrap' }}
                        >
                          {h}
                        </TableCell>
                      ))}
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {filteredTrades.map((t: any) => {
                      const isBuy = t.action === 'BUY';
                      return (
                        <TableRow
                          key={t.id}
                          hover
                          sx={{ borderLeft: `3px solid ${isBuy ? '#10b981' : '#f43f5e'}` }}
                        >
                          <TableCell sx={{ fontSize: 12.5, color: '#64748b', fontWeight: 600 }}>{t.id}</TableCell>
                          <TableCell sx={{ fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap' }}>{fmtDate(t.date)}</TableCell>
                          <TableCell>
                            <Chip
                              label={t.action}
                              size="small"
                              sx={{
                                height: 22,
                                fontSize: 11,
                                fontWeight: 800,
                                bgcolor: isBuy ? 'rgba(16, 185, 129, 0.16)' : 'rgba(244, 63, 94, 0.16)',
                                color: isBuy ? '#10b981' : '#f43f5e',
                              }}
                            />
                          </TableCell>
                          <TableCell sx={{ fontSize: 13, fontWeight: 700 }}>T#{t.tranche_num}</TableCell>
                          <TableCell align="right" sx={{ fontSize: 13, whiteSpace: 'nowrap' }}>
                            ₹{Number(t.price).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                          </TableCell>
                          <TableCell align="right" sx={{ fontSize: 13, fontFamily: 'monospace' }}>
                            {Number(t.qty).toFixed(4)}
                          </TableCell>
                          <TableCell align="right" sx={{ fontSize: 13, whiteSpace: 'nowrap' }}>
                            {fmtInr(t.value, false, 2)}
                          </TableCell>
                          <TableCell align="right" sx={{ fontSize: 13, color: '#cbd5e1' }}>
                            {t.days_held != null ? `${t.days_held}d` : '—'}
                          </TableCell>
                          <TableCell
                            align="right"
                            sx={{
                              fontSize: 13,
                              fontWeight: 700,
                              whiteSpace: 'nowrap',
                              color: t.realized_pnl == null ? '#64748b' : t.realized_pnl >= 0 ? '#10b981' : '#ef4444',
                            }}
                          >
                            {t.realized_pnl != null ? `${fmtInr(t.realized_pnl, true, 2)} (${fmtPct(t.return_pct)})` : '—'}
                          </TableCell>
                          <TableCell sx={{ fontSize: 12, color: '#94a3b8', whiteSpace: 'nowrap' }}>
                            {t.reason}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                    {filteredTrades.length === 0 && (
                      <TableRow>
                        <TableCell colSpan={10} align="center" sx={{ py: 4, color: 'text.secondary' }}>
                          No trades triggered under these parameters for {scrip}.
                        </TableCell>
                      </TableRow>
                    )}
                  </TableBody>
                </Table>
              </Box>
            </CardContent>
          </Card>
        </>
      ) : null}
    </Box>
  );
};

export default BacktestResults;
