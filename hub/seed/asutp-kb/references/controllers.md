# Контроллеры и модули расширения

Каталог `plc-kit/catalog/plc_*.json`; проверить конфигурацию из ТЗ — `hw_plc` («T60S0T + H40DI + 2×H64XDT»): каналы итогом, сколько модулей встаёт, чего нет в каталоге.

## Haiwell (Haiwell Happy)

- Первым в конфигурации идёт процессор, за ним модули по порядку на шине.
- Адреса X/Y модулей идут подряд после процессора; AI/AQ — свои регистры (см. hawell_models).
- Модули связи не занимают каналов ввода-вывода, но считаются в пределе модулей.

**Сколько модулей на процессор** (каталог Haiwell, «Max exp.»): C — без модулей; T, H, N — до 7; AC — до 3; AT, AH — до 15. Для остальных серий (B, D, AB, AN, AL, KT, A8) предела в каталоге нет — уточнить.

| Процессор | DI | DO | AI | AO | Модулей |
|---|---|---|---|---|---|
| C10S2R | 6 | 4 | 0 | 0 | 0 |
| C10S2T | 6 | 4 | 0 | 0 | 0 |
| C16S2R | 8 | 8 | 0 | 0 | 0 |
| C16S2T | 8 | 8 | 0 | 0 | 0 |
| C24S2R | 16 | 8 | 0 | 0 | 0 |
| C24S2T | 16 | 8 | 0 | 0 | 0 |
| H16S2R | 8 | 8 | 0 | 0 | 7 |
| H16S2T | 8 | 8 | 0 | 0 | 7 |
| H24S2R | 12 | 12 | 0 | 0 | 7 |
| H24S2T | 12 | 12 | 0 | 0 | 7 |
| H32S2R | 16 | 16 | 0 | 0 | 7 |
| H32S2T | 16 | 16 | 0 | 0 | 7 |
| C32S2R | 16 | 16 | 0 | 0 | 0 |
| C32S2T | 16 | 16 | 0 | 0 | 0 |
| C48S2R | 28 | 20 | 0 | 0 | 0 |
| C48S2T | 28 | 20 | 0 | 0 | 0 |
| C60S2R | 36 | 24 | 0 | 0 | 0 |
| C60S2T | 36 | 24 | 0 | 0 | 0 |
| C10S0R | 6 | 4 | 0 | 0 | 0 |
| C10S0T | 6 | 4 | 0 | 0 | 0 |
| C16S0R | 8 | 8 | 0 | 0 | 0 |
| C16S0T | 8 | 8 | 0 | 0 | 0 |
| H40S2R | 20 | 20 | 0 | 0 | 7 |
| H40S2T | 20 | 20 | 0 | 0 | 7 |
| H60S2R | 36 | 24 | 0 | 0 | 7 |
| H60S2T | 36 | 24 | 0 | 0 | 7 |
| C24S0R | 16 | 8 | 0 | 0 | 0 |
| C24S0T | 16 | 8 | 0 | 0 | 0 |
| C32S0R | 16 | 16 | 0 | 0 | 0 |
| C32S0T | 16 | 16 | 0 | 0 | 0 |
| C48S0R | 28 | 20 | 0 | 0 | 0 |
| C48S0T | 28 | 20 | 0 | 0 | 0 |
| C60S0R | 36 | 24 | 0 | 0 | 0 |
| C60S0T | 36 | 24 | 0 | 0 | 0 |
| T16S2R | 8 | 8 | 0 | 0 | 7 |
| T16S2T | 8 | 8 | 0 | 0 | 7 |
| H16S0R | 8 | 8 | 0 | 0 | 7 |
| H16S0T | 8 | 8 | 0 | 0 | 7 |
| H24S0R | 12 | 12 | 0 | 0 | 7 |
| H24S0T | 12 | 12 | 0 | 0 | 7 |
| H32S0R | 16 | 16 | 0 | 0 | 7 |
| H32S0T | 16 | 16 | 0 | 0 | 7 |
| H40S0R | 20 | 20 | 0 | 0 | 7 |
| H40S0T | 20 | 20 | 0 | 0 | 7 |
| H60S0R | 36 | 24 | 0 | 0 | 7 |
| H60S0T | 36 | 24 | 0 | 0 | 7 |
| T24S2R | 16 | 8 | 0 | 0 | 7 |
| T24S2T | 16 | 8 | 0 | 0 | 7 |
| T32S2R | 16 | 16 | 0 | 0 | 7 |
| T32S2T | 16 | 16 | 0 | 0 | 7 |
| T48S2R | 28 | 20 | 0 | 0 | 7 |
| T48S2T | 28 | 20 | 0 | 0 | 7 |
| T60S2R | 36 | 24 | 0 | 0 | 7 |
| T60S2T | 36 | 24 | 0 | 0 | 7 |
| N16S2T | 8 | 8 | 0 | 0 | 7 |
| N24S2T | 12 | 12 | 0 | 0 | 7 |
| N40S2T | 20 | 20 | 0 | 0 | 7 |
| N60S2T | 36 | 24 | 0 | 0 | 7 |
| N16S0T | 8 | 8 | 0 | 0 | 7 |
| N24S0T | 12 | 12 | 0 | 0 | 7 |
| N40S0T | 20 | 20 | 0 | 0 | 7 |
| N60S0T | 36 | 24 | 0 | 0 | 7 |
| T16S0R | 8 | 8 | 0 | 0 | 7 |
| T16S0T | 8 | 8 | 0 | 0 | 7 |
| T24S0R | 16 | 8 | 0 | 0 | 7 |
| T24S0T | 16 | 8 | 0 | 0 | 7 |
| T32S0R | 16 | 16 | 0 | 0 | 7 |
| T32S0T | 16 | 16 | 0 | 0 | 7 |
| T48S0R | 28 | 20 | 0 | 0 | 7 |
| T48S0T | 28 | 20 | 0 | 0 | 7 |
| T60S0R | 36 | 24 | 0 | 0 | 7 |
| T60S0T | 36 | 24 | 0 | 0 | 7 |
| AT16S0R | 8 | 8 | 0 | 0 | 15 |
| AT16S0T | 8 | 8 | 0 | 0 | 15 |
| AT12M0R | 4 | 4 | 2 | 2 | 15 |
| AT12M0T | 4 | 4 | 2 | 2 | 15 |
| AB16S0R | 8 | 8 | 0 | 0 | — |
| AB16S0T | 8 | 8 | 0 | 0 | — |
| AH16S0R | 8 | 8 | 0 | 0 | 15 |
| AH16S0T | 8 | 8 | 0 | 0 | 15 |
| AC10S0R | 6 | 4 | 0 | 0 | 3 |
| AC10S0T | 6 | 4 | 0 | 0 | 3 |
| AC16S0R | 8 | 8 | 0 | 0 | 3 |
| AC16S0T | 8 | 8 | 0 | 0 | 3 |
| AC12M0R | 4 | 4 | 2 | 2 | 3 |
| AC12M0T | 4 | 4 | 2 | 2 | 3 |
| AN16S0T | 8 | 8 | 0 | 0 | — |
| AL16S0R | 8 | 8 | 0 | 0 | — |
| AL16S0T | 8 | 8 | 0 | 0 | — |
| A8 | 8 | 0 | 0 | 0 | — |
| T16M2R | 8 | 6 | 1 | 1 | 7 |
| T16M2T | 8 | 6 | 1 | 1 | 7 |
| T20M2R | 8 | 6 | 4 | 2 | 7 |
| T20M2T | 8 | 6 | 4 | 2 | 7 |
| T16M0R | 8 | 6 | 1 | 1 | 7 |
| T16M0T | 8 | 6 | 1 | 1 | 7 |
| T20M0R | 8 | 6 | 4 | 2 | 7 |
| T20M0T | 8 | 6 | 4 | 2 | 7 |
| KT30M0R | 10 | 14 | 6 | 0 | — |
| B20M0R/T | 8 | 6 | 6 | 0 | — |
| B30M0R/T | 12 | 12 | 4 | 2 | — |
| D16S0R/T | 8 | 8 | 0 | 0 | — |
| B38M0R/T | 16 | 16 | 4 | 2 | — |
| B16S0R/T | 8 | 8 | 0 | 0 | — |

| Модуль | Вид | DI | DO | AI | AO |
|---|---|---|---|---|---|
| H08DI | digital | 8 | 0 | 0 | 0 |
| H08DOR | digital | 0 | 8 | 0 | 0 |
| H08DOT | digital | 0 | 8 | 0 | 0 |
| H08XDR | digital | 4 | 4 | 0 | 0 |
| H08XDT | digital | 4 | 4 | 0 | 0 |
| H16DI | digital | 16 | 0 | 0 | 0 |
| H16DOR | digital | 0 | 16 | 0 | 0 |
| H16DOT | digital | 0 | 16 | 0 | 0 |
| H16XDR | digital | 8 | 8 | 0 | 0 |
| H16XDT | digital | 8 | 8 | 0 | 0 |
| H24DI | digital | 24 | 0 | 0 | 0 |
| H24XDR | digital | 12 | 12 | 0 | 0 |
| H24XDT | digital | 12 | 12 | 0 | 0 |
| H40DI | digital | 40 | 0 | 0 | 0 |
| H36DOR | digital | 0 | 36 | 0 | 0 |
| H36DOT | digital | 0 | 36 | 0 | 0 |
| H40XDR | digital | 20 | 20 | 0 | 0 |
| H40XDT | digital | 20 | 20 | 0 | 0 |
| H64XDR | digital | 32 | 32 | 0 | 0 |
| H64XDT | digital | 32 | 32 | 0 | 0 |
| A16DI | digital | 16 | 0 | 0 | 0 |
| A16DOR | digital | 0 | 16 | 0 | 0 |
| A16DOT | digital | 0 | 16 | 0 | 0 |
| A16XDR | digital | 8 | 8 | 0 | 0 |
| A16XDT | digital | 8 | 8 | 0 | 0 |
| LR08DI | digital | 8 | 0 | 0 | 0 |
| LR08DOR | digital | 0 | 8 | 0 | 0 |
| LR08DOT | digital | 0 | 8 | 0 | 0 |
| LR08XDR | digital | 4 | 4 | 0 | 0 |
| LR08XDT | digital | 4 | 4 | 0 | 0 |
| A08DI | digital | 8 | 0 | 0 | 0 |
| A08DOR | digital | 0 | 8 | 0 | 0 |
| A08DOT | digital | 0 | 8 | 0 | 0 |
| A08XDR | digital | 4 | 4 | 0 | 0 |
| A08XDT | digital | 4 | 4 | 0 | 0 |
| S04AI024N | analog | 0 | 0 | 4 | 0 |
| S04AO024N | analog | 0 | 0 | 0 | 4 |
| S04XA024N | analog | 0 | 0 | 2 | 2 |
| S08AI024N | analog | 0 | 0 | 8 | 0 |
| S08AO | analog | 0 | 0 | 0 | 8 |
| S08XA024N | analog | 0 | 0 | 4 | 4 |
| S04TC024N | temperature | 0 | 0 | 4 | 0 |
| S08TC024N | temperature | 0 | 0 | 8 | 0 |
| S04RC024N | temperature | 0 | 0 | 4 | 0 |
| S08RC024N | temperature | 0 | 0 | 8 | 0 |
| A04AI | analog | 0 | 0 | 4 | 0 |
| A04AO | analog | 0 | 0 | 0 | 4 |
| A04XA | analog | 0 | 0 | 2 | 2 |
| A08AI | analog | 0 | 0 | 8 | 0 |
| A08AO | analog | 0 | 0 | 0 | 8 |
| A08XA | analog | 0 | 0 | 4 | 4 |
| A04TC | temperature | 0 | 0 | 4 | 0 |
| A08TC | temperature | 0 | 0 | 8 | 0 |
| A04RC | temperature | 0 | 0 | 4 | 0 |
| A04DT | temperature | 0 | 0 | 4 | 0 |
| H04DT | temperature | 0 | 0 | 4 | 0 |
| H32DT | temperature | 0 | 0 | 0 | 0 |
| LR04AI | analog | 0 | 0 | 4 | 0 |
| LR04AO | analog | 0 | 0 | 0 | 4 |
| LR04XA | analog | 0 | 0 | 2 | 2 |
| LR04DT | temperature | 0 | 0 | 4 | 0 |
| LR04TC | temperature | 0 | 0 | 4 | 0 |
| LR04RC | temperature | 0 | 0 | 4 | 0 |
| H02PW | special | 0 | 0 | 4 | 4 |
| H01WG | special | 0 | 0 | 0 | 0 |
| H02WG | special | 0 | 0 | 0 | 0 |
| H01DL | special | 0 | 0 | 0 | 0 |
| A01WG | special | 0 | 0 | 0 | 0 |
| A02WG | special | 0 | 0 | 0 | 0 |
| H01GF | special | 3 | 0 | 2 | 1 |
| A02RS | communication | 0 | 0 | 0 | 0 |
| H01ZB | communication | 0 | 0 | 0 | 0 |
| S01RS | communication | 0 | 0 | 0 | 0 |
| A01RS | communication | 0 | 0 | 0 | 0 |

## Schneider Electric (Machine Expert): Modicon M2xx + TM3

- Локально на контроллер M221/M241/M251/M262 — до 7 модулей TM3 (каталог TM3: «Local I/O Maximum configuration: 7»).
- С модулями шины TM3XTRA1 (передатчик) + TM3XREC1 (приёмник) — до 14: 7 локально + 7 удалённо.
- В зависимости от потребления модулей их может быть меньше 7 (каталог TM3, расчёт тока шины, с. 12) — итог проверяет Machine Expert при сборке конфигурации.
- TM3XTRA1/TM3XREC1 и TM3BC* (каплеры) не считаются модулями ввода-вывода.
- На M241 можно и TM2 — с ограничениями (каталог M241), в новых проектах не используем.
- Суффикс G — те же каналы, винтовые клеммы с шагом 5,08 (или пружинные); K — разъём HE10.

| Процессор | DI | DO | Выходы | Ethernet | CANopen | Модулей TM3 |
|---|---|---|---|---|---|---|
| TM241C24R | 14 | 10 | relay |  |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241C24T | 14 | 10 | transistor source |  |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241C24U | 14 | 10 | transistor sink |  |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241C40R | 24 | 16 | relay |  |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241C40T | 24 | 16 | transistor source |  |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241C40U | 24 | 16 | transistor sink |  |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CE24R | 14 | 10 | relay | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CE24T | 14 | 10 | transistor source | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CE24U | 14 | 10 | transistor sink | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CE40R | 24 | 16 | relay | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CE40T | 24 | 16 | transistor source | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CE40U | 24 | 16 | transistor sink | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CEC24R | 14 | 10 | relay | да | да | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CEC24T | 14 | 10 | transistor source | да | да | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM241CEC24U | 14 | 10 | transistor sink | да | да | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM251MESC | 0 | 0 | none | да | да | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM251MESE | 0 | 0 | none | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM262L01MESE8T | 4 | 4 | transistor | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM262L10MESE8T | 4 | 4 | transistor | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM262L20MESE8T | 4 | 4 | transistor | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM262M05MESS8T | 4 | 4 | transistor | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM262M15MESS8T | 4 | 4 | transistor | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM262M25MESS8T | 4 | 4 | transistor | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |
| TM262M35MESS8T | 4 | 4 | transistor | да |  | 7 (с TM3XTRA1+TM3XREC1 — 14) |

**Откуда предел модулей.**
- M251: каталог Modicon TM3 DIA3ED2140109EN (02.2023), «Local and remote I/O configuration»: 7 модулей локально, 14 с TM3XTRA1 + TM3XREC1 — названы M221, M241, M251 и M262; руководство на M251 не читалось.
- M262: каталог Modicon TM3 DIA3ED2140109EN (02.2023), «Local and remote I/O configuration»: 7 модулей локально, 14 с TM3XTRA1 + TM3XREC1 — названы M221, M241, M251 и M262; M262 Hardware Guide, «Maximum Hardware Configuration» (справка Machine Expert V1.1): TM262• — 7 модулей TM3 локально, с TM3XREC1 — ещё 7.

| Модуль TM3 | Вид | DI | DO | AI | AO |
|---|---|---|---|---|---|
| TM3AI2H | analog |  |  | 2 |  |
| TM3AI2HG | analog |  |  | 2 |  |
| TM3AI4 | analog |  |  | 4 |  |
| TM3AI4G | analog |  |  | 4 |  |
| TM3AI8 | analog |  |  | 8 |  |
| TM3AI8G | analog |  |  | 8 |  |
| TM3AM6 | analog |  |  | 4 | 2 |
| TM3AM6G | analog |  |  | 4 | 2 |
| TM3AQ2 | analog |  |  |  | 2 |
| TM3AQ2G | analog |  |  |  | 2 |
| TM3AQ4 | analog |  |  |  | 4 |
| TM3AQ4G | analog |  |  |  | 4 |
| TM3BCCO | bus_coupler |  |  |  |  |
| TM3BCEIP | bus_coupler |  |  |  |  |
| TM3BCSL | bus_coupler |  |  |  |  |
| TM3DI16 | digital | 16 |  |  |  |
| TM3DI16G | digital | 16 |  |  |  |
| TM3DI16K | digital | 16 |  |  |  |
| TM3DI32K | digital | 32 |  |  |  |
| TM3DI8 | digital | 8 |  |  |  |
| TM3DI8A | digital | 8 |  |  |  |
| TM3DI8G | digital | 8 |  |  |  |
| TM3DIA8 | digital | 8 |  |  |  |
| TM3DM24R | digital | 16 | 8 |  |  |
| TM3DM24RG | digital | 16 | 8 |  |  |
| TM3DM8R | digital | 4 | 4 |  |  |
| TM3DM8RG | digital | 4 | 4 |  |  |
| TM3DQ16R | digital |  | 16 |  |  |
| TM3DQ16RG | digital |  | 16 |  |  |
| TM3DQ16T | digital |  | 16 |  |  |
| TM3DQ16TG | digital |  | 16 |  |  |
| TM3DQ16TK | digital |  | 16 |  |  |
| TM3DQ16U | digital |  | 16 |  |  |
| TM3DQ16UG | digital |  | 16 |  |  |
| TM3DQ16UK | digital |  | 16 |  |  |
| TM3DQ32TK | digital |  | 32 |  |  |
| TM3DQ32UK | digital |  | 32 |  |  |
| TM3DQ8R | digital |  | 8 |  |  |
| TM3DQ8RG | digital |  | 8 |  |  |
| TM3DQ8T | digital |  | 8 |  |  |
| TM3DQ8TG | digital |  | 8 |  |  |
| TM3DQ8U | digital |  | 8 |  |  |
| TM3DQ8UG | digital |  | 8 |  |  |
| TM3SAC5R | safety |  |  |  |  |
| TM3SAC5RG | safety |  |  |  |  |
| TM3SAF5R | safety |  |  |  |  |
| TM3SAF5RG | safety |  |  |  |  |
| TM3SAFL5R | safety |  |  |  |  |
| TM3SAFL5RG | safety |  |  |  |  |
| TM3SAK6R | safety |  |  |  |  |
| TM3SAK6RG | safety |  |  |  |  |
| TM3TI4 | temperature |  |  | 4 |  |
| TM3TI4D | temperature |  |  | 4 |  |
| TM3TI4DG | temperature |  |  | 4 |  |
| TM3TI4G | temperature |  |  | 4 |  |
| TM3TI8T | temperature |  |  | 8 |  |
| TM3TI8TG | temperature |  |  | 8 |  |
| TM3TM3 | temperature |  |  | 2 | 1 |
| TM3TM3G | temperature |  |  | 2 | 1 |
| TM3XFHSC202 | counter |  |  |  |  |
| TM3XFHSC202G | counter |  |  |  |  |
| TM3XHSC202 | counter |  |  |  |  |
| TM3XHSC202G | counter |  |  |  |  |
| TM3XREC1 | bus_expansion |  |  |  |  |
| TM3XTRA1 | bus_expansion |  |  |  |  |
| TM3XTYS4 | tesys |  |  |  |  |
