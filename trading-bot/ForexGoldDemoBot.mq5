//+------------------------------------------------------------------+
//| ForexGoldDemoBot: rule-based breakout trader for DEMO accounts   |
//|                                                                  |
//| Entry: a closed bar finishes beyond the high/low of the previous |
//| N bars. Stop: ATR multiple. Target: fixed multiple of the stop.  |
//| Attach to ONE chart only; it trades every symbol in InpSymbols.  |
//+------------------------------------------------------------------+
#property copyright "Demo use only"
#property version   "1.00"
#property description "Breakout bot for forex and gold. Refuses to run on real accounts."

#include <Trade\Trade.mqh>

input string          InpSymbols        = "EURUSD,GBPUSD,USDJPY,XAUUSD"; // Symbols, named as your broker names them
input ENUM_TIMEFRAMES InpTimeframe      = PERIOD_H4; // Timeframe
input int             InpLookback       = 20;    // Breakout lookback (bars)
input int             InpAtrBars        = 14;    // ATR length (bars)
input double          InpAtrStop        = 2.0;   // Stop distance (x ATR)
input double          InpReward         = 2.0;   // Target (x stop distance)
input double          InpRiskPercent    = 0.5;   // Risk per trade (%, max 1)
input double          InpCommission     = 0.0;   // Round-trip commission per lot (account currency)
input int             InpMaxOpen        = 2;     // Most trades open at once
input double          InpDailyLoss      = 2.0;   // No new trades today after this loss (%)
input double          InpMaxDrawdown    = 10.0;  // Close all and shut down at this drawdown (%)
input double          InpMaxSpreadShare = 10.0;  // Skip if spread exceeds this % of the stop
input int             InpNewsMinutes    = 30;    // Avoid high-impact news within these minutes (0 = off)
input int             InpEntryMinutes   = 15;    // Enter only this soon after a bar opens (minutes)
input long            InpMagic          = 26122701; // ID that marks this bot's trades

CTrade   g_trade;
string   g_symbols[];
datetime g_done[];          // last bar already dealt with, per symbol
string   g_key;             // prefix for values that survive a restart
bool     g_journalDue = true;
string   g_lastStatus = "";

//--- helpers --------------------------------------------------------

bool InTester() { return MQLInfoInteger(MQL_TESTER) != 0; }

bool IsDemo()
{
   return InTester() || AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO;
}

double Saved(string name, double fallback)
{
   string key = g_key + name;
   if(!GlobalVariableCheck(key))
      return fallback;
   return GlobalVariableGet(key);
}

void Save(string name, double value)
{
   GlobalVariableSet(g_key + name, value);
}

void Status(string text)
{
   if(text == g_lastStatus)
      return;
   g_lastStatus = text;
   Print(text);
   Comment("ForexGoldDemoBot: " + text);
}

//--- start and stop -------------------------------------------------

int OnInit()
{
   if(!IsDemo())
   {
      Alert("ForexGoldDemoBot only runs on demo accounts. Nothing was traded.");
      return INIT_FAILED;
   }
   if(InpLookback < 2 || InpAtrBars < 2 || InpAtrStop <= 0 || InpReward <= 0 ||
      InpRiskPercent <= 0 || InpRiskPercent > 1.0 || InpMaxOpen < 1 ||
      InpDailyLoss <= 0 || InpMaxDrawdown <= 0 || InpMaxDrawdown > 50 ||
      InpMaxSpreadShare <= 0 || InpNewsMinutes < 0 || InpEntryMinutes < 1 ||
      InpCommission < 0)
   {
      Alert("ForexGoldDemoBot: a setting is out of range (risk can't exceed 1%).");
      return INIT_PARAMETERS_INCORRECT;
   }

   int count = StringSplit(InpSymbols, ',', g_symbols);
   if(count < 1)
      return INIT_PARAMETERS_INCORRECT;
   ArrayResize(g_done, count);
   for(int i = 0; i < count; i++)
   {
      StringTrimLeft(g_symbols[i]);
      StringTrimRight(g_symbols[i]);
      if(!SymbolSelect(g_symbols[i], true))
      {
         Alert("ForexGoldDemoBot: your broker has no symbol named '" + g_symbols[i] +
               "'. Copy the exact name from Market Watch.");
         return INIT_PARAMETERS_INCORRECT;
      }
      // Never enter part-way through a bar that was already open at start.
      g_done[i] = iTime(g_symbols[i], InpTimeframe, 0);
   }

   g_key = "FGDB_" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "_";
   g_trade.SetExpertMagicNumber((ulong)InpMagic);
   g_trade.SetDeviationInPoints(30);
   if(!EventSetTimer(5))
      return INIT_FAILED;
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   Comment("");
}

void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   if(trans.type == TRADE_TRANSACTION_DEAL_ADD)
      g_journalDue = true;
}

//--- positions ------------------------------------------------------

int CountOwn()
{
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) > 0 && PositionGetInteger(POSITION_MAGIC) == InpMagic)
         n++;
   return n;
}

// Includes manual trades, so the bot never merges with or doubles one.
bool SymbolBusy(string symbol)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) > 0 && PositionGetString(POSITION_SYMBOL) == symbol)
         return true;
   return false;
}

void CloseOwn(bool onlyWithoutStop)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || PositionGetInteger(POSITION_MAGIC) != InpMagic)
         continue;
      if(onlyWithoutStop && PositionGetDouble(POSITION_SL) > 0)
         continue;
      g_trade.SetTypeFillingBySymbol(PositionGetString(POSITION_SYMBOL));
      if(!g_trade.PositionClose(ticket))
         Print("Close failed, will retry: ", g_trade.ResultRetcodeDescription());
   }
}

//--- account protection ---------------------------------------------

// Returns true when new trades are allowed.
bool AccountAllowsTrading()
{
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(equity <= 0)
      return false;

   datetime now = TimeTradeServer();
   double today = (double)(now - now % 86400);
   if(Saved("day", 0) != today)
   {
      Save("day", today);
      Save("dayEquity", equity);
   }
   double peak = MathMax(Saved("peak", equity), equity);
   Save("peak", peak);

   if(Saved("halted", 0) == 0 && equity <= peak * (1 - InpMaxDrawdown / 100))
   {
      Save("halted", 1);
      Alert("ForexGoldDemoBot: drawdown limit reached. Closing trades and shutting down.");
   }
   if(Saved("halted", 0) != 0)
   {
      CloseOwn(false);
      Status("SHUT DOWN after the drawdown limit. See the README before restarting.");
      return false;
   }

   if(equity <= Saved("dayEquity", equity) * (1 - InpDailyLoss / 100))
      Save("dayHalt", today);
   if(Saved("dayHalt", 0) == today)
   {
      Status("Daily loss limit reached. No new trades until tomorrow.");
      return false;
   }
   return true;
}

//--- news -----------------------------------------------------------

bool CurrencyHasNews(string currency, datetime now)
{
   MqlCalendarValue values[];
   int margin = InpNewsMinutes * 60;
   ResetLastError();
   if(!CalendarValueHistory(values, now - margin, now + margin, NULL, currency))
   {
      if(GetLastError() == 0)
         return false;
      Print("News calendar unavailable, so not trading ", currency);
      return true;
   }
   for(int i = 0; i < ArraySize(values); i++)
   {
      MqlCalendarEvent event;
      if(!CalendarEventById(values[i].event_id, event))
         return true;
      if(event.importance == CALENDAR_IMPORTANCE_HIGH)
         return true;
   }
   return false;
}

bool NewsNearby(string symbol)
{
   // MT5's strategy tester has no calendar.
   if(InpNewsMinutes == 0 || InTester())
      return false;
   datetime now = TimeTradeServer();
   string base  = SymbolInfoString(symbol, SYMBOL_CURRENCY_BASE);
   string quote = SymbolInfoString(symbol, SYMBOL_CURRENCY_PROFIT);
   if(base != "XAU" && CurrencyHasNews(base, now))
      return true;
   return CurrencyHasNews(quote, now);
}

//--- trading --------------------------------------------------------

// +1 buy, -1 sell, 0 nothing. Uses closed bars only. False = no data yet.
bool ReadSignal(string symbol, int &side, double &atr)
{
   MqlRates bars[];
   ArraySetAsSeries(bars, true);
   int need = MathMax(InpLookback, InpAtrBars) + 1;
   if(CopyRates(symbol, InpTimeframe, 1, need, bars) != need)
      return false;

   double high = bars[1].high;
   double low  = bars[1].low;
   for(int i = 2; i <= InpLookback; i++)
   {
      high = MathMax(high, bars[i].high);
      low  = MathMin(low, bars[i].low);
   }
   atr = 0;
   for(int i = 0; i < InpAtrBars; i++)
      atr += MathMax(bars[i].high, bars[i + 1].close) - MathMin(bars[i].low, bars[i + 1].close);
   atr /= InpAtrBars;

   side = 0;
   if(bars[0].close > high)
      side = 1;
   else if(bars[0].close < low)
      side = -1;
   return true;
}

double LotsFor(string symbol, ENUM_ORDER_TYPE type, double entry, double stop)
{
   double result = 0;
   if(!OrderCalcProfit(type, symbol, 1.0, entry, stop, result) || result >= 0)
      return 0;
   double capital = MathMin(AccountInfoDouble(ACCOUNT_BALANCE), AccountInfoDouble(ACCOUNT_EQUITY));
   double lots = capital * InpRiskPercent / 100 / (-result + InpCommission);

   double step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
   if(step <= 0)
      return 0;
   lots = MathMin(lots, SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX));
   lots = NormalizeDouble(MathFloor(lots / step + 1e-9) * step, 8);
   if(lots < SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN))
      return 0;   // never round up past the risk budget

   double margin = 0;
   if(!OrderCalcMargin(type, symbol, lots, entry, margin) ||
      margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.5)
      return 0;
   return lots;
}

// Returns true when this bar is finished with, false to try again shortly.
bool TryTrade(string symbol)
{
   int side = 0;
   double atr = 0;
   if(!ReadSignal(symbol, side, atr))
      return false;
   if(side == 0 || atr <= 0 || SymbolBusy(symbol))
      return true;
   if(CountOwn() >= InpMaxOpen)
   {
      Print(symbol, ": signal skipped, already at the open-trade limit");
      return true;
   }
   if(SymbolInfoInteger(symbol, SYMBOL_TRADE_MODE) != SYMBOL_TRADE_MODE_FULL)
      return true;

   MqlTick tick;
   if(!SymbolInfoTick(symbol, tick) || tick.bid <= 0 || tick.ask < tick.bid)
      return false;
   double distance = atr * InpAtrStop;
   if(tick.ask - tick.bid > distance * InpMaxSpreadShare / 100)
      return false;   // often settles minutes after rollover
   if(NewsNearby(symbol))
      return false;

   int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
   if(distance <= (SymbolInfoInteger(symbol, SYMBOL_TRADE_STOPS_LEVEL) + 1) * point)
      return true;

   ENUM_ORDER_TYPE type = side > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
   double entry  = side > 0 ? tick.ask : tick.bid;
   double stop   = NormalizeDouble(entry - side * distance, digits);
   double target = NormalizeDouble(entry + side * distance * InpReward, digits);
   if(stop <= 0 || target <= 0)
      return true;

   double lots = LotsFor(symbol, type, entry, stop);
   if(lots <= 0)
   {
      Print(symbol, ": signal skipped, the smallest lot would break the risk or margin limit");
      return true;
   }

   g_trade.SetTypeFillingBySymbol(symbol);
   bool sent = g_trade.PositionOpen(symbol, type, lots, entry, stop, target, "breakout");
   uint code = g_trade.ResultRetcode();
   if(sent && (code == TRADE_RETCODE_DONE || code == TRADE_RETCODE_DONE_PARTIAL ||
               code == TRADE_RETCODE_PLACED))
      Print(symbol, side > 0 ? ": BUY " : ": SELL ", lots, " stop ", stop, " target ", target);
   else
      Print(symbol, ": order rejected: ", g_trade.ResultRetcodeDescription());
   return true;       // one attempt per bar, so a timeout can't cause a duplicate
}

void OnTimer()
{
   if(!IsDemo())
   {
      Status("Not a demo account. Stopped.");
      ExpertRemove();
      return;
   }
   if(!InTester() && !TerminalInfoInteger(TERMINAL_CONNECTED))
   {
      Status("Waiting for a connection to the broker.");
      return;
   }
   if(g_journalDue && !InTester())
      g_journalDue = !WriteJournal();

   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED))
   {
      Status("Paused: Algo Trading is switched off.");
      return;
   }
   CloseOwn(true);    // a position with no stop should never exist
   bool allowed = AccountAllowsTrading();
   if(allowed)
      Status("Running.");

   for(int i = 0; i < ArraySize(g_symbols); i++)
   {
      datetime bar = iTime(g_symbols[i], InpTimeframe, 0);
      if(bar == 0 || bar == g_done[i])
         continue;
      if(g_done[i] == 0 || !allowed || TimeTradeServer() - bar > InpEntryMinutes * 60)
         g_done[i] = bar;
      else if(TryTrade(g_symbols[i]))
         g_done[i] = bar;
   }
}

//--- journal --------------------------------------------------------

// Rebuilds the file from account history, so trades that closed while
// MT5 was off are included. Same columns as the forex-gold-trader skill.
bool WriteJournal()
{
   if(!HistorySelect(0, TimeTradeServer() + 86400))
      return false;
   int file = FileOpen("trading-journal.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(file == INVALID_HANDLE)
      return false;
   FileWriteString(file, "date,pair,side,entry,stop,exit,cost,r,setup,note\r\n");

   int total = HistoryDealsTotal();
   for(int i = 0; i < total; i++)
   {
      ulong open = HistoryDealGetTicket(i);
      if(HistoryDealGetInteger(open, DEAL_ENTRY) != DEAL_ENTRY_IN ||
         HistoryDealGetInteger(open, DEAL_MAGIC) != InpMagic)
         continue;

      long id = HistoryDealGetInteger(open, DEAL_POSITION_ID);
      double volume = 0, value = 0, closed = 0, closedValue = 0, net = 0, gross = 0;
      ulong first = 0;
      datetime when = 0;
      for(int j = 0; j < total; j++)
      {
         ulong deal = HistoryDealGetTicket(j);
         if(HistoryDealGetInteger(deal, DEAL_POSITION_ID) != id)
            continue;
         double v = HistoryDealGetDouble(deal, DEAL_VOLUME);
         double p = HistoryDealGetDouble(deal, DEAL_PRICE);
         gross += HistoryDealGetDouble(deal, DEAL_PROFIT);
         net   += HistoryDealGetDouble(deal, DEAL_PROFIT) + HistoryDealGetDouble(deal, DEAL_SWAP) +
                  HistoryDealGetDouble(deal, DEAL_COMMISSION) + HistoryDealGetDouble(deal, DEAL_FEE);
         if(HistoryDealGetInteger(deal, DEAL_ENTRY) == DEAL_ENTRY_IN)
         {
            if(first == 0)
               first = deal;
            volume += v;
            value += v * p;
         }
         else
         {
            closed += v;
            closedValue += v * p;
            when = (datetime)HistoryDealGetInteger(deal, DEAL_TIME);
         }
      }
      if(first != open || volume <= 0 || closed < volume - 1e-8)
         continue;    // counted already, or still open

      string symbol = HistoryDealGetString(open, DEAL_SYMBOL);
      bool buy = HistoryDealGetInteger(open, DEAL_TYPE) == DEAL_TYPE_BUY;
      double stop = HistoryOrderGetDouble((ulong)HistoryDealGetInteger(open, DEAL_ORDER), ORDER_SL);
      double entry = value / volume;
      double exit = closedValue / closed;
      double risk = 0;
      if(stop <= 0 || !OrderCalcProfit(buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, symbol,
                                       volume, entry, stop, risk) || risk >= 0)
         continue;
      double r = net / -risk;
      double cost = (gross - net) / -risk * MathAbs(entry - stop);

      string day = TimeToString(when, TIME_DATE);
      StringReplace(day, ".", "-");
      FileWriteString(file, StringFormat("%s,%s,%s,%.5f,%.5f,%.5f,%.5f,%.4f,breakout,bot\r\n",
                      day, symbol, buy ? "long" : "short", entry, stop, exit, cost, r));
   }
   FileClose(file);
   return true;
}
//+------------------------------------------------------------------+
