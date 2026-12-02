# Trading Bot Audit Checklist

<!-- Derived from VIBEKIT.md Section 4 & Section 5. Required whenever the project is a trading bot. -->

## API Key & Broker Permissions
- [ ] Broker API key is restricted to trade-only permissions
- [ ] Withdrawal and transfer permissions are explicitly disabled on all API keys
- [ ] API keys and secrets are stored in `.env` / secret manager and never hardcoded

## Rate Limits & Exchange Quotas
- [ ] Broker rate limits are enforced in client/throttling layer (e.g., Delta India: 20,000 weighted quota / 5 min, 500 matching-engine ops/sec per product)
- [ ] Backoff and retry logic respects rate-limit headers without triggering bans

## Global Halt & Kill Switches
- [ ] Global `TRADING_HALTED` flag exists and is checked immediately before every order submission
- [ ] Kill switch triggers automatically after 3 consecutive API errors
- [ ] Kill switch triggers automatically when WebSocket disconnect exceeds 30s
- [ ] Kill switch triggers automatically after 2 consecutive LLM timeouts
- [ ] Kill switch behavior (halting new orders and alerting) verified by automated tests

## Position Sizing & Risk Limits
- [ ] `kelly_fraction <= 0.5` enforced in sizing logic and validated by tests
- [ ] Risk per trade `<= 2%` of equity enforced before order placement
- [ ] Total portfolio leverage `<= 5x` enforced across open positions and pending orders

## Pre-Live Validation Gates
- [ ] Historical backtest completed and documented
- [ ] Walk-forward validation completed without look-ahead bias
- [ ] Monte Carlo simulation completed to stress-test drawdown and tail risk
- [ ] 4 weeks of continuous dry-run / paper trading completed cleanly before enabling live trading
