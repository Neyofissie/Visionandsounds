# Forex and gold demo bot (MetaTrader 5)

Trades breakouts on 4-hour charts: EURUSD, GBPUSD, USDJPY and XAUUSD. It refuses to run on real accounts. It follows fixed rules and does not predict prices.

## Install

You need MT5 on a computer; the phone app can't run bots, but you can watch the trades there.

1. In MT5, log in to your **demo** account.
2. Choose **File > Open Data Folder**, then open `MQL5`, then `Experts`. Copy `ForexGoldDemoBot.mq5` there.
3. Double-click the file to open MetaEditor and press **F7**. It should report 0 errors.
4. Back in MT5, right-click **Expert Advisors** in the Navigator and choose **Refresh**.

## Backtest first

1. Press **Ctrl+R** to open the Strategy Tester and pick `ForexGoldDemoBot`.
2. Set the timeframe to H4, the period to several years, and the modelling to "Every tick based on real ticks".
3. Set the deposit to match your demo account and press **Start**.
4. Judge it on a later period you did not use to choose settings. The tester has no news filter, so live results will differ.

## Run on demo

1. Open one H4 chart and drag the bot onto it. Use **one chart only**: it trades every listed symbol by itself.
2. If it says a symbol doesn't exist, copy your broker's exact name (such as `XAUUSDm`) from Market Watch into the Symbols setting.
3. Tick **Allow Algo Trading** in the bot's window and switch on **Algo Trading** in the toolbar.
4. Keep the computer on, awake and online. Weeks can pass with few trades.

## Stopping it

- **Pause:** switch off Algo Trading in the toolbar. Open trades keep their stop and target at the broker, but the bot's loss limits no longer act.
- **Stop fully:** remove the bot from the chart, then close any open trades yourself.

## Safety limits

| Limit | Default |
|---|---|
| Risk per trade | 0.5% (1% is the most it accepts) |
| Open trades | 2 |
| Daily loss | 2%, then no new trades until the next server day |
| Drawdown from peak | 10%, then closes its trades and shuts down |
| High-impact news | no entries within 30 minutes either side |

Price gaps can push a loss past any of these. The daily and drawdown limits measure the whole account, so manual trades, deposits and withdrawals affect them.

If the smallest lot would risk too much, the trade is skipped. This is common for gold on small accounts.

After a drawdown shutdown, review the results first. To restart, press **F3** in MT5, delete the entries beginning `FGDB_`, and attach the bot again.

## Results

Closed trades are saved to `MQL5/Files/trading-journal.csv`. The bot rebuilds this file, so make notes in a copy. The `forex-gold-trader` skill can analyse it.
