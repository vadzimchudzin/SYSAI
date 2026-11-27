# Контроллер → среда → язык → инструмент агента

Среда определяется маркой контроллера; язык — тем, что умеет среда и что генерирует агент. Если в документах
только модель без марки — по таблице «как выглядит модель».

| Марка | Как выглядит модель | Среда | Язык, который пишет агент | Инструмент агента |
|---|---|---|---|---|
| Haiwell | `T60S0T`, `AT16S0T`, `AC10S0R`, `N24S2T`, `H16S2R`, `C32S0T`, модули `H40DI`, `A16XDT`, `S04XA024N` | Haiwell Happy V2 | **только LD** (готовый проект `.gpc`) | haiwell-happy: `hawell_models`, `hawell_export`, `hawell_read` |
| Schneider | `TM241CE24T`, `TM251MESE`, `TM262…`, `M2xx`, `M5xx` | EcoStruxure Machine Expert | ST (LD для Machine Expert пока не генерируется) | plc-kit, machine-expert |
| Weintek (панель) | `cMT3072X`, `cMT2108X2`, `MT8071iE`, `eMT…` | EasyBuilder Pro | экраны `.cmtp/.emtp` | ebpro-cmtp, ebpro-mnemoscheme |
| ONI / Flexem (панель) | панели ONI, Flexem FE… | ONI Visual Studio (среда экранов) | экраны | oni-project |

## Правила

- **Haiwell** распознаётся по модели: `hawell_models {text}` находит процессор и модули в тексте ТЗ или спецификации
  (и модель, набранную кириллическими буквами-двойниками, «Т60S0Т»). Модели нет в справочнике Happy — это не Haiwell.
- Контроллер и модули записываются в спецификацию строкой `project.controller`: `"Haiwell T60S0T + H40DI + 2×H64XDT"`.
  Порядок — как модули стоят на шине: от него зависят адреса X/Y (см. `haiwell.md`).
- Связь панели и контроллера (OPC UA или Modbus TCP/RTU) решает `plc_link` по обеим моделям.
- ONI Visual Studio — среда **экранов**, не контроллеров.

## Чего агент пока не делает (не обещать)

- LD для Machine Expert; ST для Haiwell (в Happy его нет).
- Загрузку программы в контроллер: компилирует и загружает инженер.
