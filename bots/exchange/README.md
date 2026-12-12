# Viper Exchange
Sponsored by [Viper Ping](https://t.me/viperping).

## Install on Ubuntu/Debian
```bash
curl -fsSL https://raw.githubusercontent.com/Th3St4R/viper-exchange/main/install.sh -o /tmp/viper-exchange-install.sh && sudo bash /tmp/viper-exchange-install.sh
```
Review installer first. Enter bot token, numeric admin ID and optional CoinGecko demo / ExchangeRate-API keys locally. Manage with `sudo viperexchange`.

Telegram: /start, /admin, /health. BotFather: /setinline for inline mode, /setprivacy to disable group privacy, then re-add bot. Only one polling instance per token.

Features: Persian/English conversion, Nobitex crypto markets, CoinGecko/Kraken USD rates, ExchangeRate-API reference fiat rates, PNG cards, real historical charts where available, sponsor settings, custom emoji IDs with fallback, textual inline results, SQLite statistics and systemd service. Iranian fiat rates are USDT cross estimates, not independent cash-market quotes. Forex freshness depends on provider. Unsupported rates return unavailable. No fabricated charts.

Admin commands: /setbrand, /setsponsor, /setad, /setemoji coin|money|time ID, /emojiid (reply to custom emoji), /health. Premium emoji depends on Telegram eligibility.

Initial release: no Redis, WebSocket streaming, alerts, photographic inline mode, or full interactive admin dashboard yet. Live connectivity must be validated on target server.

Data: /var/lib/viper-exchange. Secrets: /etc/viper-exchange/bot.env. Backup archives contain secrets; keep private. Exchange rates by https://www.exchangerate-api.com .


## Market card and assets update

- 1800×1012 PNG cards, asset-specific palettes and medallions. The chart is genuine OHLC, not a reconstruction from sampled closing prices. Crypto: Nobitex IRT and CoinGecko/Kraken USD; domestic precious metals, coins and selected free-market currencies: daily source-origin OHLC from Iran Market Data/TGJU public JSON snapshots. Gold/coin/silver prices use explicitly verified units and recorded timestamps, not the intrinsic gold value of a coin. The public feed publishes snapshots around every 30 minutes and daily archives; last trading-session prices can be old on holidays. Stale/flagged or unavailable data is rejected. Cross rates are estimates, and unsupported chart pairs show "OHLC history unavailable".
- Try: ۲ گرم طلا، طلای ۲۴ عیار، سکه امامی، سکه بهار آزادی، نیم سکه، ربع سکه، سکه گرمی، نقره، نقره ۹۲۵، اونس طلا، اونس نقره، پلاتین، پالادیوم، نفت برنت، دلار آزاد.
- Caption includes requested amount, converted values, native High & Low per unit where available, timestamp and source. Do not treat reference or cross rates as executable market prices.
- /gifts: current official Telegram Bot API sendable-gift catalog, prices in Stars and availability; paginated. /nft followed by a t.me/nft link or just paste the link for unique gift metadata via getUniqueGift. "gift Plush Pepe" searches a dated collection directory. This is not a marketplace floor-price or sale-history feed; no fabricated resale prices. /stars shows a dated Fragment purchase-price observation, and conversion only uses a reference no older than seven days. It does not represent a universal purchase/sale price. No purchases are made by these features.
- If a custom welcome message has already been saved, use /texts → restore default or edit it to include the new features; saved custom content is not overwritten.
- Sources: https://github.com/iran-market/iran-market.github.io ; https://github.com/gift-club/telegram-gifts-dataset ; https://core.telegram.org/bots/api ; https://docs.coingecko.com ; https://github.com/nobitex/docs-api . Provider availability and live Telegram rendering must be tested on the VPS.

## Artwork and range fix
The renderer loads `assets/market-atlas.jpg` (3x3 fixed artwork atlas) when present and caches each blank card; the live price and real OHLC are rendered on a copy. Unmapped assets use their own symbol and palette, not a misleading logo. CoinGecko `/coins/markets` supplies real high_24h/low_24h; an available intraday OHLC range is labeled as chart range, and missing ranges are explicitly shown. Update ViperBot Manager first so the updater includes the assets folder.

## Fixed artwork update

The central updater ships all 18 fixed artwork cards in assets/market-cards.tar.gz. Dedicated cards cover BTC, ETH, USDT, TON, SOL, TRX, DOGE, USD, EUR, GBP, AED, IRT/IRR, gold, Iranian coins, silver, Brent oil and Stars; OTHER is a neutral fallback. Price captions retain the time and High & Low, with only a short reference/last-market marker where needed. Source paragraphs and the support button have been removed. No fabricated highs, lows or OHLC data are used.


## Market tools (central ViperBot updater)

Run sudo viperbot, select Exchange then Update. Existing SQLite data is retained.
- Private commands: /favadd BTC IRT, /favdel BTC IRT, /favorites; /alert BTC IRT > 1000000000, /alerts, /alertdel ID. Alerts are one-shot, checked approximately every 30 seconds; data older than 15 minutes is skipped. /holding BTC 0.1 50000000 records quantity and total acquisition cost in toman; /portfolio, /holdingdel BTC. This is a manual portfolio, not exchange account integration.
- /chart 1H BTC USD: aggregates complete contiguous real bars only; timeframe availability depends on the provider history. No artificial OHLC. 
- /marketadmin lists admin commands: warm cache, rate cache TTL, provider stats/enable-disable, user blocking, maintenance, verified channel scheduling and explicit-confirmation broadcast. /channeladd @channel 15 BTC,USD,GOLD18 posts separate cards every 15 minutes after the bot is granted channel posting rights. /channeldel removes the schedule. /broadcast replies to a message and requires confirmation.
- Inline photo results reuse a recently uploaded Telegram photo file ID (otherwise textual inline results). No external image host or storage chat is required for this fallback.
- /design retains text/button/emoji settings. Existing gift and NFT functionality remains; new default welcome buttons focus on markets. All provider freshness and actual Telegram delivery must be validated on the VPS.


## Button navigation
Private /start includes Market Tools and (only for the configured administrator) Admin Panel, even with a customized welcome layout. Favorites, alerts, portfolio and chart selection have inline menus and guided inputs, including confirmation before deletion. Admin panel includes source controls, cache, health, statistics, channel registration, user blocking, broadcast with confirmation and appearance editing. Legacy commands remain usable. Fixed navigation/control buttons are not part of the customizable public keyboard; main welcome buttons can still be edited. Chart timeframes still depend on source data.

## Compact quote captions
Default captions now follow the compact English-unit layout: asset code, price(s), signed change, one-line High & Low per available currency, then timestamp. Estimated/reference prices carry a small ≈ indicator instead of a paragraph. Sponsor remains on the image and configured buttons. On first startup only, old quote-specific text overrides are backed up in SQLite as caption_layout_v1_backup and reset to the compact defaults; existing currency emoji IDs, welcome text, button settings and other user data remain intact. Later /design edits persist as usual.

## Simplified welcome menu
The default welcome menu now has just Market Tools, Add to Group and Viper Ping; the admin entry is added only in the administrator's private chat. Quote requests are typed, and the favorites/alerts/portfolio/chart buttons live in Market Tools. One-time migration backs up and compacts old customized welcome keyboards while retaining existing sponsor/group/custom links and emoji IDs. Saved custom welcome text is preserved; the new emoji-rich default is available by restoring the welcome text in Design.


## Fast Market + Mini App
Update via central manager (assets folder is included). Hot price/photo snapshots are prepared in the background, requests share a single flight, chart retrieval does not block a cold quote, and Telegram file IDs are reused for the same image. First requests, unavailable providers, uploads and Telegram network latency are not guaranteed subsecond. The dashboard shows real market quotes and real OHLC only; missing data is marked unavailable. An optional custom JPG template (1648x928, blank data fields) can be installed from Admin > طرح داشبورد.
Smart calculator: type "100 USD + 20 USDT to IRT", "2 BTC - 500 USD به تومان", or "5 میلیون تومان چند گرم طلا میشه؟". No arbitrary code evaluation.
Mini App: the bot serves HTTP only on 127.0.0.1:8765 by default (MINIAPP_PORT overrides). Set up a dedicated domain DNS record to the VPS and a trusted HTTPS reverse proxy. For example, a Caddy site (replace the hostname):

```caddy
exchange.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

Then set the HTTPS URL in Admin > تنظیم Mini App (or MINIAPP_URL in the service env). The app button is shown in private chat. Telegram initData is HMAC verified, age limited, and all personal reads are scoped to the authenticated user. API endpoints are rate limited. The app has market, chart, calculator and personal tools (add/delete alerts and favorites, edit holdings, live portfolio valuation). Never expose the local port directly or include the bot token in web client code. Live HTTPS and Telegram delivery require deployment verification.

Optional fast image storage: Admin > Speed and Cache > private image cache channel. Create a dedicated private channel, grant the bot posting/deletion rights, and enter its numeric -100 ID. The worker pre-uploads the six popular quote cards (one attempt per two seconds), records file IDs, and deletes its previous card per asset; it disables the feature if the channel becomes public. This avoids uploading the same card on the first user request when the pre-upload has succeeded. It is disabled by default; Telegram latency is still external.

## Bundled gold dashboard artwork
The Viper black/gold dashboard artwork ships with the source as `assets/dashboard-template.webp` (compressed 824×464 background, rendered at 1648×928 with full-resolution dynamic labels). It is active automatically when no admin-uploaded 1648×928 JPEG override exists. The central update already copies `assets`; no manual upload or setup is necessary. A previously uploaded override remains in the data directory. Resetting the dashboard in Admin selects the bundled design again. Mini App icon crops also use the bundled artwork automatically.

## Expanded currency coverage and Mini App repair
The curated crypto list is available without catalog discovery; unique additional CoinGecko assets are discovered on demand. The curated USD quote list shares one market API batch; fiat codes and Persian country aliases support broad cross-currency conversions, subject to provider availability. Reference FX rates are not guaranteed real-time or local cash prices. Same-asset arithmetic (100 تتر + 200 تتر, 2 سکه + 3 سکه) returns the same unit without any provider call; mixed assets default to IRT or the requested destination. The Mini App JavaScript was rebuilt, syntax checking added to CI, and searchable paginated catalog plus health endpoint /healthz added. Open the app via the Telegram private-chat Web App button. It still requires a public HTTPS reverse proxy to local 127.0.0.1:8765; the admin Mini App settings report local health and configured URL. No public network settings are changed automatically.

## Dashboard clarity and dual calculator output
The bundled decorative background is sharpened and key labels and data surfaces redrawn natively at 1648×928. A user-uploaded native-resolution override remains supported and unchanged. Dashboard JPEG is now encoded at quality 97 with no chroma subsampling; the HD file button sends the same render as a Telegram document without photo compression. Exact arithmetic remains available even if the optional local conversion fails; totals in non-IRT units now include their toman equivalent when a quote is available (1.8-second optional timeout), in both chat and Mini App.

## Minimal user navigation
Dashboard is sent as a photo with refresh/back only; the old HD callback opens the ordinary dashboard. Calculator replies have no keyboard; type another expression to calculate again. Add-to-group is on the home screen rather than repeated on quote cards. Existing custom quote layouts are backed up once and redundant group/duplicate actions removed, preserving sponsor, refresh, other unique custom actions and premium icons. Alerts keep add/delete/back; favorites and portfolio retain useful live-price refresh controls. Rendering quality and custom dashboard artwork are unchanged.

## Simple appearance editor
For a configurable public button, select it and choose Edit text and emoji: the bot shows its current formatted label and accepts one new text message. Action/link, row, and style remain unchanged. The first custom emoji anywhere in the input becomes the single leading Telegram button icon; other custom emoji become normal Unicode glyphs in the label. Omitting a custom emoji removes the old custom icon. Preview and confirmation precede saving. Advanced editing/addition still supports action, color, and row. For editable message templates, the bot displays the current formatted text with literal live placeholders (or the full welcome message), accepts normal Telegram formatted text with multiple custom emoji entities, and previews sample data before saving. Keep the relevant placeholders to retain dynamic values. Existing settings require no migration. Fixed internal navigation buttons remain fixed.

## Typed shortcuts and editable help
Type بازار, وضعیت بازار, داشبورد, داشبورد بازار, مارکت, بازار امروز, market, market status, dashboard or market dashboard to send the same cached dashboard image as the Market Tools button. The exact normalized keywords are checked before currency parsing, after admin/user editing flows. The shortcut works in private and group chats where Telegram delivers normal text messages; group replies omit private navigation controls. Type راهنما/help or /help, or tap the new Help button for a guide to all core user features. The welcome help button is added once to saved layouts without replacing their settings and can be edited/removed through Design. Help text and dashboard caption/error are editable in Design. Mini App access is conditional on configuration.

## Private-only required sponsor membership
Admin → Required join: register up to ten public sponsor channels by username/link, or private channels by numeric ID plus valid invitation link. Bot must be administrator in each channel. Off by default. When on, all registered channels must be joined for private chat and personal Mini App APIs, and private alert delivery. Group and inline queries/callbacks never require sponsor membership; admin is exempt. The last channel removal disables enforcement. Short membership cache (30s success, 5s failure), forced recheck, and channel membership update invalidation. Existing group privacy configuration in BotFather is unchanged. The texts for membership prompts and confirmation are editable in Design. API failures temporarily deny private access. Private invite links provided by the admin must actually belong to the specified channel. No member list is exported. Advertising link settings remain independent of mandatory channels.

## Local currency history
TRY, AED and other listed free-market fiat pairs now prefer direct Iranian market prices per unit, rather than a global USD cross. USD/TRY and 23 other verified free-market symbols use daily provider OHLC in IRT/IRR; JPY is normalized from 100 yen. Flagged/derived bars remain excluded and the actual last chart date is shown. USDT and other Nobitex IRT pairs try 15-minute bars first, then daily provider OHLC (or verified daily USDT feed if available). Daily extrema never replace current session/24h extrema. Hot cache includes TRY/AED, and history uses a bounded cold wait and invalidates matching cached image when real history arrives. No chart is fabricated and unavailable sources remain unavailable; quote and chart coverage depend on VPS connectivity.

## Enhanced real market charts
Individual cards retain their original artwork and include OHLC high/low/open, net movement or genuine base-volume, high/low markers, last completed close line, MA20 when sufficient bars exist, range change, date labels, and secondary price if available. Daily crypto histories can fall back to published TGJU OHLC and Kraken daily bars; local crypto fallback accepts sampled daily OHLC only if the feed explicitly records at least two observed ticks and no price-quality flags. Dashboard zero/missing local change is compared to the last verified prior daily close when available, distinctly labelled D CLOSE; unknown changes show a dash, genuine zero stays neutral. No daily chart extrema are presented as today's range. Weekly aggregation uses completed interior weeks; history availability and actual latency remain provider dependent.

## Fixed quote sources (no automatic source switching)
Local cryptocurrency quotes, including USDT and BTC, use only Nobitex's direct rial markets, divided by ten exactly once for toman. A shared all-rial-markets API snapshot is cached for 10 seconds, with an 8-second retry cooldown on failure. USD/IRT and listed local fiat, gold, coins, commodities use their designated Iran Market Data symbols; timestamps older than 90 minutes are rejected rather than silently substituted. Global crypto/USD uses CoinGecko markets only. Other fiat uses the fixed ExchangeRate-API reference; intentional cross conversions are estimates. IRR/IRT and free-market aliases normalize into one price cache; dashboard and rendered card caches recheck the underlying quote. Unavailable direct markets show unavailable instead of switching exchanges or substituting a USD cross, including during closures. Historical chart sources may still differ, but cannot overwrite price. Nobitex statistics timestamp means fetch time, not exact trade time. Live provider connectivity and actual exchange prices still need verification on the VPS.

TGJU-backed symbols also reject unexpected upstream source labels. A dashboard containing unavailable cards has a five-second retry cache to avoid continuously rendering on a closed market.

## 24K and cash melted gold
GOLD24 uses TGJU GOLD_24K_IRR (toman per gram). MELTED uses TGJU GOLD_FUTURES (cash melted gold, toman per mesghal), separate from MESGHAL (GOLD_MESGHAL_IRR). The aggregator currently labels GOLD_FUTURES as gram, but the original provider https://www.tgju.org/profile/gold_futures explicitly quotes per mesghal; the verified symbol-specific override keeps the reported toman number unchanged and accepts only unit size 1. No generic unit overrides or alternate pricing sources. Both have daily OHLC, search aliases, calculator, gold-themed cards, and warm cache. Existing saved MESGHAL holdings/favorites remain unchanged. The fixed six-tile dashboard layout is unchanged.

## Last recorded TGJU rate
If the original quote is older than 90 minutes, the same fixed TGJU symbol is usable for up to 72 hours only when the upstream row explicitly reports non-stale, no quality flags, and a valid check within 90 minutes. Original timestamp and price are preserved; cards, captions, dashboard, calculator and Mini App label it last recorded / not live. Old or flagged checks still fail. No substitution with USDT, no artificial timestamp refresh. Existing alert freshness guard remains in effect.

## Fixed Tehran dollar sell source and conversion cards
USD/IRT uses the public Alanchand Tehran cash USD sell page only (not the TGJU snapshot or USDT). Fetch cached for 60 seconds; parse explicitly labelled sell rate and published Tehran date; reject conflicting converter price, missing dates or quotes older than 72h. Mark data older than 15 minutes or flagged by the page as last recorded, not live. The HTML extraction is not an official API; verify actual server access and page layout. No alternate source on failure. TGJU USD candles are disabled for the new market to avoid false history or percentages. Amount-aware cards show input, total and meaningful unit rate; missing chart no longer occupies blank space. Other asset sources unchanged. Inline multi-unit results use text rather than a misleading unit-price image.

## Split Telegram market dashboards
Type `کریپتو` for nine global USD crypto tiles (BTC, ETH, SOL, TON, LTC, XMR, XRP, BNB, TRX); type `بازار` for twelve non-crypto tiles covering Iranian FX, gold, coins, silver and Brent. Each uses native-resolution three-column black/gold artwork, timestamp and actual price/change. Missing data stays a dash, and Brent stays USD per barrel. The two grids use separate caches, the existing fixed quote sources, warm cache, and their own refresh callback. Single-asset requests still use existing cards. Existing custom dashboard art and legacy Mini App dashboard are preserved separately; the new Telegram grids are drawn programmatically and do not use that template.

## Custom luxury crypto artwork
Admin > طرح کریپتو accepts a JPEG document (1579×996, max 5 MB) for the Viper nine-tile luxury artwork. Stored persistently as crypto-luxury-template.jpg in DATA_DIR. The renderer clears the designated data panels and sample footer before drawing actual prices, percentages, dates and missing-data markers; the original snake and 3D coin icons remain. No baked sample candles are used. Enter 0 in the upload flow to return to the default grid. Iran dashboard and individual cards remain unchanged. The high-resolution artwork file is supplied separately and must be uploaded once; it is not embedded in this commit.

## Telegram data backups and consolidated artwork
Admin > فایل‌ها و طرح‌ها lists existing custom artwork and provides create/download-latest backup buttons. Legacy JPEGs move on startup into DATA_DIR/assets (existing destination files take priority). The existing artwork upload handlers use these persistent paths. The old market template still applies to the legacy Mini App dashboard only. Backup ZIPs are generated using SQLite online backup (including committed WAL data) and known custom JPEGs without stopping the service, stored with mode 0600 under DATA_DIR/backups (normally /var/lib/viper-exchange/backups). The latest 10 are retained. The administrator alone receives the ZIP in private chat; it contains private user data and settings, so store securely. Files larger than 49 MB remain on disk. No environment file, token, API keys from the environment, or recursive backup files are included. For a full configuration backup including credentials use the existing server-side viperbot Backup menu; keep it private. To migrate manually, install the bot on the destination using the same token/admin, stop both old and new services, preserve destination data/config, extract trusted ZIP's bot.sqlite3 and assets/ into the configured DATA_DIR, remove destination SQLite WAL/SHM only while stopped after preserving destination data, set ownership to the destination service user and start only the destination. Reconfigure HTTPS/reverse proxy separately. No in-bot restore or automatic off-server storage is implemented.

## Iran market luxury template
Admin > فایل‌ها و طرح‌ها > طرح بازار ایران accepts the dedicated 1671×941 JPEG document (up to 5 MB). Each of the 12 slots maps to the existing IRAN_GRID in exact reference order: USD EUR TRY / GOLD18 GOLD24 MELTED / EMAMI HALF QUARTER / SILVER999 AED BRENT. Prices, units, actual change and quote timestamps are drawn into blank slots, without fake chart data. Missing rates or changes are dashes. Brent remains USD per barrel, gold per gram, melted gold per mesghal. Stored in DATA_DIR/assets/iran-luxury-template.jpg, included in all new data ZIP backups, and removable by entering 0 in the upload flow. Existing crypto template and legacy Mini App art are unaffected. File is supplied separately and must be uploaded once; no source changes to providers.

## Dashboard appearance editor
Iran and crypto captions are directly accessible in Design and Texts; dashboard button scopes support the existing label and premium custom emoji editor. The obsolete source/time caption line is removed from the default and once from stored Iran caption text, with the old value backed up and surviving UTF-16 entity offsets remapped. Dates inside images remain. Caption input is limited to 900 UTF-16 units. Telegram supports one custom icon per button, while message text supports multiple custom emoji entities; delivery falls back to ordinary emoji if Telegram rejects premium formatting. Fixed internal admin prompts and text painted into artwork remain outside this editor.

## Silver stale-session and caption repair
SILVER999 and SILVER925 keep their fixed TGJU gram/toman symbols. The upstream may retain the last published silver quote across multiple inactive sessions; allow up to seven days only for these two symbols, only when rechecked within 90 minutes, explicitly non-stale and without quality flags. Display the original timestamp and last-recorded (not live) status. All other age limits unchanged. No synthetic ounce conversion or fallback source. The obsolete dashboard caption sentence is stripped from saved captions during migration and at rendering, including restored backups, preserving remaining custom text and emoji offsets.
