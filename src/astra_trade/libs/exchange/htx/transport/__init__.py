"""HTX 底层接入：配置、签名、限频、REST/WebSocket 客户端与协议模型。

本子包只做与交易所的传输与协议转换，不含交易策略或账户状态；
行情与交易实现在 :mod:`astra_trade.libs.exchange.htx.market` 与
:mod:`astra_trade.libs.exchange.htx.trading`。
"""
