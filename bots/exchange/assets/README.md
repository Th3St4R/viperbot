# Viper Exchange fixed artwork

The 18 generated, precomposed 1800x1012 market cards are included in market-cards.tar.gz. The renderer reads only named JPEG members under assets/cards/; it never extracts or executes archive contents. Every quote overlays current price, date and genuine OHLC candles on a fixed card. Gold and Iranian coins have distinct cards. Unsupported/less common currencies use OTHER, a neutral globe-themed card. The normal ViperBot updater includes the entire assets directory. No separate manual artwork upload is required.
