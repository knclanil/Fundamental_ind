# 10.0 candidate — five-year asset prices
Based on 9.1.2. Existing fundamentals and market jobs retained. Deploy complete archive to main and run Assets - Historical Price Acquisition once. Four scheduled runs per day continue due work; no self-dispatch. Shared concurrency with existing acquisition. Existing Turso secrets required. No reset.

75 distinct registry entries: 45 indices (including existing sector/factor/thematic indices), 16 additional Yahoo instruments, 14 source-required entries. Index prices reuse existing table. Commodity futures are USD quoted global references, not Indian spot or investable total returns. FX quote currency INR. No automatic currency conversion. Candidate Yahoo and NSE identifiers not live verified. No claim of five-year completeness until evidence arrives. Coverage status AVAILABLE is a coarse date/count screen, not calendar-gap verification. PARTIAL_HISTORY remains visible. No historical deletion. Storage guard checked before each asset; monthly read/write quotas not measured. Existing company price and fundamental workflows unchanged; autonomous 9.2 orchestration not implemented.

## Source-required entries
Fixed income (10), zinc, nickel, lead, palm oil require verified benchmark source and data. No fabricated series or yield substitution. CSV import support: place `asset_imports/<code>.csv` in repo, columns `code,currency,price_type,date,Open,High,Low,Close,Adj Close,Volume`. Date ISO YYYY-MM-DD; Close mandatory; other numeric fields optional. Use registry metadata; verify provenance externally before import. CSV source label identifies import, not original provider. This is a manual fallback, not an automated source integration. For these entries source status is SOURCE_REQUIRED until data is supplied. Registry names for bonds are generic targets, not verified index identifiers.

## Queries
```sql
SELECT * FROM vw_asset_acquisition_progress ORDER BY asset_class,code;
SELECT * FROM vw_asset_daily_prices WHERE code='GOLD' ORDER BY trading_date DESC LIMIT 20;
SELECT status,count(*) FROM misc_asset_queue GROUP BY status;
```
Multiple source histories can coexist; do not aggregate without selecting source. No rotation analytics in this release. Evidence artifact asset-price-evidence contains requested dates, attempts, status, source coverage in DB queue, changed rows. Local tests use synthetic data only.
