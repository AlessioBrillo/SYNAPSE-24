# Averyn × Synapse — Interfacce (v2)

> **Stato di questo documento.** Descrive le interfacce che SYNAPSE-24 espone e **a chi servono davvero**. Una versione precedente presentava il Data Plane HTTP come il canale con cui Averyn "importa le sessioni" etichettandole con una sorgente propria del Data Plane e mostra pagine dedicate a readiness, sonno, stress e HRV. Non è così: gli ADR di Averyn (0010, 0011, 0014, 0026) stabiliscono che Averyn è l'unico *system of record*, **non chiama mai il Data Plane** e non ha un token condiviso per interrogare i dati di tutti, e nessun punteggio "readiness" viene calcolato da nessuna parte di questo repository.

Averyn non tocca il firmware: consuma interfacce standard e contratti versionati. Le fonti di verità sono in `contracts/` e in `tools/check_interfaces.py`.

## Che cosa consuma Averyn (livelli di integrazione)

| Livello | Canale | Contratto | Stato in SYNAPSE-24 |
|---|---|---|---|
| **L0** | BLE standard: Heart Rate `0x180D` (`0x2A37`), Battery `0x180F`, Device Information `0x180A` | Bluetooth SIG. Un RR, se presente, è in **1/1024 s** | Pubblicato dalla band: **solo HR e contatto, mai RR** (l'RR è sotto il consenso `rr_recording` e viaggia nel frame v2, dove il telefono lo maschera; un'app generica collegata alla band lo riceverebbe in chiaro). Il valore è leggibile anche senza sottoscrizione, finché è recente |
| **L1** | BLE: feature, status, metadati degli stream e control point sul servizio consumer `f9e08ffd-…` | `contracts/gatt_v2.json` (generato; versione in `config/hardware.yaml`). `contracts/gatt_v1.json` è **ritirato** (resta per storia) | v2 in codice, compilato; non provato con un telefono o una band |
| **L2** | Import di un file FIT con i campi sviluppatore `synapse_*` | `contracts/fit_developer_fields.json` | Scrittura/lettura nell'SDK; Averyn non lo legge ancora |
| **L3** | Job di analisi (worker stateless) con credenziale per job | `contracts/schemas/worker_job_result.json` | Worker esiste; la credenziale per job (ADR-0011) **non è implementata** |

Il **Data Plane HTTP** descritto sotto è uno strumento di ricerca **locale**: serve a chi sviluppa o analizza sessioni sulla propria macchina. Averyn non lo usa.

## Contratto GATT del servizio consumer

- **v1 (ritirato).** Nessuna band con la v1 è mai stata distribuita e nessun consumatore la fissa più. `contracts/gatt_v1.json` resta byte per byte com'è (sha256 `0c6b9e38…88a9`, LF; `tools/check_interfaces.py` lo impone) come documento storico. **Dalla 2.3 il firmware non registra più la characteristic di feature v1**: un client che la cerca non la trova. (Il suo frame era di **23 byte**, misurato con `sizeof` dal vero header; la struttura resta nel firmware solo come record d'ingresso del writer FIT.)
- **v2 (versione corrente: vedi `contracts/gatt_v2.json`, campo `version`; la fonte è `ble.consumer_v2.version` in `config/hardware.yaml`).** Quattro characteristic nuove sullo stesso servizio, quindi un client v1 non le vede: *Feature v2* (notify, 27 B), *Status* (read + notify, 40 B), *Stream Metadata* (read: id, formato, canali, unità, frequenza, scala di ogni stream) e *Control Point* (write: start / stop / frequenza / `set_time`). Layout, offset, sentinelle, unità e scala di ogni campo sono generati da `config/hardware.yaml` in `contracts/gatt_v2.json`; i golden vector (feature e status) sono in `contracts/vectors/consumer_v2.json`, generati con l'encoder `synapse_device.consumer` da `scripts/make_consumer_vectors.py`. La 2.1 corregge la 2.0 prima che qualcuno la fissasse: aggiunge `motion_artifact` (il `ppg_map` della v1, che l'L1 di Averyn mostra), un'unica definizione dei bit di `flags` per feature e status, le sentinelle di `stress_level` e `sport_type` (255), `ppg_skipped` e `power_dropped` nello Status, e per ogni stream l'unità da mostrare (`display_unit`, `display_per_wire`: il giroscopio viaggia in mrad/s ma si mostra in °/s, il magnetometro in 0,01 µT ma si mostra in µT).
- **Un valore uguale alla sentinella "non disponibile" non è una misura**: va letto come `null`, mai come `0`.
- **Start/Stop** governano gli stream *raw*; feature e status continuano e riportano lo stato nel flag `transmitting`. Una nuova connessione parte con gli stream attivi.
- **`set_time`** (`[4][epoch_ms u64 LE]`): la band non ha né RTC né rete; il telefono le dà l'ora a ogni connessione. Un valore precedente al 2020-01-01 è rifiutato (`bad_argument`).
- Il flag `charging` vale solo se il bit POWER di `sensor_health` è acceso; altrimenti la band non lo sa e il bit è 0.
- Il feature v2 richiede un MTU ≥ 30: i client Android devono chiederlo esplicitamente (la band lo chiede a sua volta alla connessione).
- Il servizio *research* (raw: ECG, PPG, IMU, power) è sottoscritto da Averyn **solo con lo scope di consenso `raw_signals`** (livello L1R, ADR-0030 di Averyn, accettato): è così che si vedono le forme d'onda, e solo in Averyn. Contratto del frame: `contracts/raw_frame_v1.json`; vettori: `contracts/vectors/raw_frame_v1.json`; sessioni sintetiche con risposta attesa: `contracts/fixtures/band_scenarios_v1.json`.

## Dalla 2.5 alla 2.6: il link va cifrato (MVP-3.6)

Nessun layout cambia, ma **un client 2.5 che non sa associarsi non riceve più nulla** dai servizi Synapse. Le regole sono in `gatt_v2.json`, `link_security`.

1. **Tutto il servizio consumer e tutto il servizio research richiedono un link cifrato**: letture, scritture e iscrizioni, compresi `stream_metadata` e la configurazione. Restano aperti battito `0x180D`, batteria `0x180F` e informazioni `0x180A`: senza associazione la band è una normale fascia (L0).
2. **Come si presenta il rifiuto**: errore ATT `0x05` (Insufficient Authentication) da un telefono sconosciuto, `0x0F` (Insufficient Encryption) da uno già associato il cui link non è ancora cifrato. **La band non avvia mai l'associazione**: la chiede il telefono, quando la persona dà il primo consenso, così chi usa solo il battito non vede richieste.
3. **LE Secure Connections, Just Works, chiavi conservate** dalle due parti. L'associazione "legacy" è rifiutata.
4. **Le iscrizioni non sopravvivono alla connessione**, neanche tra dispositivi associati: vanno riscritte ogni volta, dopo la cifratura. Senza iscrizione non parte nulla, quindi un consenso ritirato non lascia stream attivi.
5. **Posti limitati**: uno nell'immagine prodotto, tre in quelle da banco. Un telefono in più riceve un'associazione fallita. La persona tiene premuto BOOT per 5 secondi a band accesa: la band dimentica tutti e si riavvia.
6. **Quando solo un lato ha dimenticato**: se la band è stata azzerata, il telefono deve dimenticarla nelle impostazioni Bluetooth e riassociarsi; se è il telefono ad averla dimenticata e i posti sono pieni, serve BOOT.
7. **Nuovi sha256** (LF): `gatt_v2.json` `4ea8204b…f0aa`, `vectors/consumer_v2.json` `f65207da…dbf9` (cambia solo la versione), `raw_frame_v1.json` `58f8984b…7e6c`, `vectors/raw_frame_v1.json` `cd1f5362…ef7e` (questi due invariati). Fixture invariate.

## Dalla 2.4 alla 2.5: solo un'aggiunta (MVP-3.0, Kit 2.0)

**Un client 2.4 continua a funzionare senza modifiche**, anche con il Kit 2.0. Il re-pin serve solo a ricevere il canale verde.

1. **Nuovo stream raw `ppg_green`**: id `0x08`, characteristic `A1B2C3D4-E5F6-4A7B-8C9D-0E1F2A3B4C7A`, 50 Hz, 1 canale `s32`, conteggi ADC. È il LED verde del MAX30101; ha gli stessi istanti di `ppg` (rosso, IR), che non cambia.
2. **Uno stream elencato può restare muto**: `stream_metadata` dice com'è fatto uno stream, non che la band abbia il sensore. `mag` tace sul Kit 2.0 (l'ICM-42688-P non ha il magnetometro), `ppg_green` tace sul kit AD8232. Nessun valore finto viene mandato al suo posto.
3. **ECG**: sempre 500 Hz in µV. Sul Kit 2.0 `timestamp_us` è l'istante all'elettrodo (il ritardo di 32,3 ms del filtro è già tolto) e i campioni hanno la cadenza del quarzo del sensore.
4. **Nuovi sha256** (LF; storico, sono quelli della 2.5): `gatt_v2.json` `0bc801da…0d77`, `vectors/consumer_v2.json` `cb8ac2ea…f02c`, `raw_frame_v1.json` `58f8984b…7e6c`. Invariati: `vectors/raw_frame_v1.json` `cd1f5362…ef7e` e tutte le fixture.

## Dalla 2.3 alla 2.4: cosa deve fare Averyn al re-pin (MVP-2.21)

Nessun layout cambia; cambia **un significato** che Averyn oggi sbaglia: a ogni connessione la band riparte con le `sequence` da 0 (già prima della 2.4, ma il contratto non lo diceva). Senza il nuovo bit, una riconnessione entro ~64 frame scartava i frame come "in ritardo" (fino a un minuto di feature e POWER), oltre veniva letta come un riavvio.

1. **Nuovi sha256** (LF): `gatt_v2.json` `36e86e0e…39d5`, `vectors/consumer_v2.json` `12124541…5f7a`, `raw_frame_v1.json` `0766dc8e…63a7`, `vectors/raw_frame_v1.json` `cd1f5362…ef7e` (storico: sono quelli della 2.4). Cambiano anche `fixtures/band_scenarios_v1.json` e i tre file `fixtures/session_60s.*` (rigenerati).
2. **`link_start`**: bit 2 dei `flags` del frame raw, bit 4 dei `flags` del feature v2. È alto sul **primo frame di quello stream dalla connessione**: la `sequence` riparte da lì, e non è né una perdita né un frame in ritardo, qualunque fosse il valore precedente. L'orologio della band **non** riparte con il collegamento: se `timestamp_us` (raw) o `t_dev_ms` (feature) è più basso del frame precedente, la band si è riavviata nel frattempo (riavvio); altrimenti è una riconnessione e la linea del tempo continua, con un buco pari all'interruzione.
3. **`ecg_signal_absent`**: bit 5 dei `flags` di feature e status. L'ingresso ECG non si muove da secondi (front-end morto o scollegato), cosa che il pin di lead-off non vede. 0 se l'ECG non si è inizializzato.
4. **`dropped_frames` dello status** conta le notifiche che lo stack ha rifiutato e che la band **ritenta**: da solo non è una perdita di dati (la perdita vera è nei buchi di `sequence` e nel byte `dropped`).
5. **Fixture nuove**: `reconnect_early` e `reconnect_late` (raw) e una riconnessione a 60 s nella sessione `l1` (`expected.reconnects`); vanno rigiocate.
6. Dopo il re-pin: `python scripts/check_averyn_pin.py <checkout di Averyn>`.

## Dalla 2.2 alla 2.3: cosa deve fare Averyn al re-pin

Storico: gli sha256 sotto sono quelli della 2.3.

SYNAPSE-24 non tocca Averyn. Quando Averyn riallinea i suoi file, questo è l'elenco completo (nessun layout cambia, quindi un client 2.2 continua a decodificare; ma **un significato cambia**: vedi il punto 8):

1. **Nuovi sha256** (LF): `gatt_v2.json` `ede7b591…1b00`, `vectors/consumer_v2.json` `d9db318e…8e73`, `raw_frame_v1.json` `eabc1503…e7e6`, `vectors/raw_frame_v1.json` `a89cef20…420f`. Il vettore `consumer_v2.json` ha sezioni nuove (`stream_metadata`, `control`, `heart_rate_measurement`, `feature_sequence_wrap`) e `contract_version` dice la versione.
2. **Le UUID del servizio research sono ora in `gatt_v2.json`** (`research_service`: servizio + una characteristic per stream + `sync`): non servono più copie scritte a mano da `gatt_v1.json`.
3. **La characteristic di feature v1 non esiste più** sulla band. Chi la sottoscriveva usa il feature v2.
4. **Flag attivi nel feature v2 e nello status**: `lead_off` (bit 1) è alto quando l'ingresso LO+ dell'AD8232 segnala un elettrodo staccato. **0 significa "non segnalato", non "contatto verificato"**: con il pin non cablato resta 0. `clock_wrapped` (bit 3) è alto dopo che `t_dev_ms` (uptime in ms, u32) ha fatto il giro (49,7 giorni).
5. **POWER (stream raw): il canale `battery` vale −1 quando la tensione del bus non è quella di una cella LiPo (3,0–4,4 V)**: con l'USB a 5 V la percentuale sarebbe stata 100 %. Va letto come "non disponibile", non come una percentuale negativa.
6. **`ecg_quality` è sempre 255 (non disponibile)**: non esiste ancora un indice di qualità ECG vero e il valore non va mostrato.
7. **MTU ATT preferito 247** (era 256 per il default di NimBLE): il dato nel contratto e quello della band ora coincidono. Dopo la connessione la band chiede intervallo 15–30 ms, data length 251 e PHY 2M; il telefono può rifiutare.
8. **`flags` bit 1 del frame raw = `power_is_model` (solo stream POWER)**: la corrente del frame è il **modello a livelli** della band (un obiettivo), non una misura dell'INA219 (INA219 assente o lettura fallita). Il bit è in `raw_frame_v1.json` (`flag_bits`) ma **non era nell'elenco della 2.2**: un decoder che legge solo il bit 0 mostra un modello come se fosse misurato. Va letto, e una registrazione che ne contiene non deve presentare la potenza come misurata. Lo recepisce il re-pin 2.3 preparato per Averyn, in una PR separata (`SynapseRawHeader.powerIsModel`, conteggio per stream in `SynapseRawSession`); la sua API e la sua vista web non lo espongono ancora.

## MVP-2.20: re-pin dei soli vettori raw

La versione resta 2.3. Cambia `vectors/raw_frame_v1.json`: un frame POWER con `power_is_model` e `battery = −1`, e il campo `power_is_model` in ogni atteso. Dopo ogni modifica a `contracts/`: `python scripts/check_averyn_pin.py <checkout di Averyn>`.

## Regole del frame raw (servizio research)

Queste regole stavano solo nella SOP e nei commenti di `config/hardware.yaml`; chi decodifica i frame le deve conoscere.

- **ECG**: interi a 16 bit in **µV all'elettrodo** (`(ADC − metà scala) / guadagno`), non conteggi dell'ADC. Il valore **satura a circa +1,3 / −1,5 mV** (range dell'ADC e guadagno 1100× sono nominali, da misurare sul banco): un picco R saturato è un picco trovato ma di ampiezza non affidabile.
- **Il primo secondo dopo l'accensione non viene inviato** (la band lo usa per misurare il livello di riposo dell'AD8232), e dopo un lead-off lungo seguito da elettrodi appoggiati lo rimisura (un altro secondo senza campioni). Quel secondo è un buco della sequenza interna, riportato in `dropped`.
- **`dropped` conta campioni, non frame** (saturato a 255): sono i campioni che la band ha perso *prima* di costruire il frame (anello pieno, coda piena, overflow della FIFO del PPG, campione fuori ordine). Un frame perso *dopo*, per il collegamento radio, è invece un buco nella `sequence` a 16 bit del singolo stream.
- **`sequence`**: per stream, 16 bit, incrementata solo quando lo stack BLE **accetta** la notifica. Un frame rifiutato riparte con lo stesso numero e gli stessi campioni. Un numero uguale o più vecchio di quello visto è un frame in ritardo o ripetuto (non un buco); un salto indietro oltre 64 frame è un riavvio della band (il suo orologio riparte da zero). **Dalla 2.4** il primo frame di ogni connessione porta `link_start` (bit 2): lì la sequenza riparte, e decide l'orologio se è un riavvio o una riconnessione.
- **Tempo**: `timestamp_us` è il tempo del **primo** campione del frame (32 bit bassi dell'orologio della band, in µs); i campioni successivi distano un periodo dello stream (`rate_hz` in `gatt_v2.json`). Il bit 0 di `flags` dice che il contatore a 32 bit ha fatto il giro dal frame precedente dello stesso stream (ogni 71,58 minuti); il tempo a 64 bit si ricostruisce con lo scambio di sync.
- **IMU**: il sensore campiona al doppio della frequenza di lettura, quindi ogni lettura trova un campione nuovo (niente duplicati).

## Consensi e campi

Averyn applica il consenso sul telefono, **prima di scrivere** (`maskSynapseFeatureFrame`); la band non conosce i consensi. Byte del feature v2 e scope che li autorizza:

| Campo (offset) | Scope richiesto | Senza consenso |
|---|---|---|
| `rr_last` (10), `rr_count` (12) | `rr_recording` | 255/65535 (non disponibile) |
| `rmssd_ms` (20), `sdnn_ms` (22) | `hrv_analysis` | 65535 (non disponibile) |
| `stress_level` (16) | `stress_monitoring` | 255 (non disponibile) |
| l'intero frame feature e lo status | `signal_quality` | non scritto |
| i frame raw (servizio research) | `raw_signals` | non scritti |

Un frame di versione sconosciuta non viene interpretato. Il Heart Rate Measurement standard non porta RR proprio per questo.

## Endpoint HTTP (Data Plane locale, `127.0.0.1:8000`)

Base path: `/api/v1`. Gli errori sono HTTP veri: una sessione inesistente è **404** (prima era `200` con un corpo `{"error": …}`).

| Endpoint | Metodo | Descrizione |
|---|---|---|
| `/sessions` | GET | Elenco sessioni indicizzate (ID, dispositivo, finestra, stream, durata). |
| `/sessions/{session_id}` | GET | Dettaglio sessione. `path` è **relativo** alla directory delle sessioni. |
| `/sessions/{session_id}/report` | GET | **SessionReport v1** (vedi sotto). |
| `/metrics` | GET | Metriche aggregate (n sessioni, per formato, campioni totali). |
| `/jobs/types` | GET | Tipi di job supportati dal worker. |
| `/jobs/run` | POST | Esegue inline un job su un file della directory delle sessioni. |

Altri percorsi: `/api/health` (liveness, aperta), `/api/status` (n. sessioni; `current_tier` è `null` in modalità solo-software), `/api/config` (manifest hardware). Il viewer (`/live`, `/ws/live`) non esiste più (vedi sotto). `/api/live/*`, `/api/control/*` rispondono **501**: richiedono un dispositivo. Anche queste sono dietro il token: con `SYNAPSE_API_TOKEN` impostata una chiamata senza credenziale riceve **401** prima di arrivare al 501.

Corpo di `POST /api/v1/jobs/run`:

```json
{ "computation_type": "hrv_trends|stress_daily|sqi_report|sleep_staging", "file_path": "sessione.fit" }
```

`file_path` è il percorso relativo restituito dall'API (o un percorso assoluto dentro una root consentita).

## Sicurezza del Data Plane (locale)

Il Data Plane è **local-only**: il compose lo pubblica su `127.0.0.1:8000`, e avviato direttamente ascolta su loopback (`SYNAPSE_API_HOST` per cambiarlo; il container imposta `0.0.0.0` solo perché la mappatura della porta funzioni).

### Bearer token (opzionale)

Se `SYNAPSE_API_TOKEN` è impostata, **ogni** route `/api/*` richiede `Authorization: Bearer <token>`; mancante o errato = HTTP 401. `/api/health` resta aperta (non contiene dati). Senza token l'API è aperta per lo sviluppo locale (WARNING in avvio).

Questo token è un controllo d'accesso a uno strumento locale. **Non è** la credenziale che Averyn userebbe per un utente (ADR-0011: nessun token condiviso che possa interrogare i dati di qualunque utente; per L3 Averyn conia una credenziale per job).

### Nessun viewer in questo repository

Il viewer locale (`/live`, `/ws/live`) è stato **rimosso**: tutta la visualizzazione e l'analisi visiva di ciò che la band misura vive in Averyn ([ADR-0030](https://github.com/AlessioBrillo/averyn/blob/main/docs/adr/0030-synapse-contract-v2-1-and-raw-signals.md) lì). Qui restano firmware, contratti, vettori e test; l'API HTTP sotto è uno strumento di test locale.

### CORS

Origini esplicite, mai il wildcard: di default il dev server Vite (`http://localhost:5173`, `http://127.0.0.1:5173`), estese con `SYNAPSE_CORS_ORIGINS`.

### Confini dei path (`POST /api/v1/jobs/run`)

Ogni `file_path` è risolto (`Path.resolve()`) e deve cadere in una *root consentita*: la directory delle sessioni più le root di `SYNAPSE_DATA_ROOTS`. Un percorso relativo è risolto rispetto alla directory delle sessioni e **non può uscirne** (`../x` è rifiutato). Un percorso esterno viene rifiutato **senza mai essere aperto** (`ok=false`, `error="path outside allowed roots"`). Nessuna risposta contiene percorsi assoluti del server.

## Contratti machine-readable (`contracts/`)

| File | Contenuto |
|---|---|
| `contracts/gatt_v1.json` | Contratto GATT v1, **ritirato**: invariato byte per byte come documento storico (sha256 verificato da `check_interfaces`), non più registrato dal firmware. |
| `contracts/gatt_v2.json` | Contratto consumer v2 (UUID, layout con offset e sentinelle, metadati degli stream, control point). **Generato** da `config/hardware.yaml`. |
| `contracts/vectors/consumer_v2.json` | Golden vector, generati dall'encoder dell'SDK e riprodotti byte per byte dal firmware C: feature e status, **metadati degli stream**, **control point** (scritture accettate e rifiutate con il codice d'errore), **Heart Rate Measurement**, una **sequenza di feature attraverso il giro dei 16 bit**. |
| `contracts/raw_frame_v1.json`, `contracts/vectors/raw_frame_v1.json` | Frame raw del servizio research (header, id degli stream, formati) e i suoi vettori. |
| `contracts/fit_developer_fields.json` | Descrittore canonico degli 8 FIT developer field. `synapse_sleep_stage`: **0=W 1=N1 2=N2 3=N3 4=REM, 255 = non disponibile** (prima descritto in tre modi diversi). |
| `contracts/schemas/worker_job_result.json` | JSON Schema dei payload dei 4 job. |
| `contracts/schemas/session_report.json` | JSON Schema del SessionReport v1. |

Strumenti di guardia: `tools/check_interfaces.py` (id dei field FIT tra firmware, SDK, export e worker; **significato** dell'enum del sonno; UUID confrontati per intero **e a coppie stream→UUID in ogni copia scritta a mano**; congelamento del v1; v2) e `tools/generate_contracts.py --check` (gli artefatti generati non possono divergere dal manifest).

## Payload dei job (worker stateless)

Gli istanti `window_start` sono **secondi Unix** per i file FIT e XDF (prima erano secondi FIT per un input FIT). **Eccezione (MVP-3.0): per il sidecar raw** il payload porta `time_base: "recording_s"` e gli istanti sono secondi dall'inizio della registrazione (l'orologio del telefono in `t_rx_ns`), perché il sidecar non contiene un'ora assoluta.

**Sidecar raw (`<id>.synapse-raw.bin` sul telefono, `synapse/<id>.raw.bin` nell'export; solo `hrv_trends`, `source: "synapse-raw-sidecar"`).** L'HRV viene dall'ECG raw. Un frame perso è un buco, una riconnessione (`link_start`) continua la linea del tempo, un riavvio della band divide la registrazione in tratti analizzati separatamente, senza finestre a cavallo (`restarts`). Ogni finestra dice quanta parte è stata davvero registrata (`coverage`), `lost_frames` conta i frame ECG mai arrivati. Versione dell'algoritmo: `hrv-trends-py-v2`. Chi invoca il job deve verificare **prima** i consensi `raw_signals` e `hrv_analysis`: il worker non li conosce. L'invocazione da Averyn (credenziale per job, ADR-0011) non esiste ancora: il ponte manuale è `scripts/averyn_report.py`, che legge lo zip dell'export dell'account sul PC del suo proprietario.

| Job | Input | Output chiave |
|---|---|---|
| `hrv_trends` | FIT o XDF | finestre: `rmssd_ms`, `sdnn_ms`, `mean_rr_ms`, `hr_mean_bpm`, fonte. Da XDF: stesse finestre dell'export (`utils.windows.window_bounds`); il flusso PPG ha un rilevatore proprio |
| `stress_daily` | FIT (`synapse_stress`) | `stress_level`, probabilità, `daily_average`, `peak_stress`, `recovery_periods`, `stress_episodes`. Lo stato 3 (*unknown*, il triage non ha girato) **non è un'etichetta**: un file senza etichette risponde `insufficient_data` |
| `sqi_report` | FIT (`synapse_sqi`/`map`/`ecg_quality`) | `sqi`, `map`, `ecg_quality` (**null** se nessuna finestra è valida), `per_channel`, `window_s` |
| `sleep_staging` | XDF con stream **EEG** (YASA) | `sleep_stage` (0..4, o 255/null se non classificato), `confidence` (null senza stadio), `epoch_s`, `hypnogram`, `input_modality: "eeg"` |

`sleep_staging` accetta **solo EEG**; un file PPG/IMU-only restituisce errore e non rivendica mai "YASA sleep staging". Un consumatore deve gestire `null` e `255`.

## SessionReport v1

Restituito da `GET /sessions/{id}/report`: `report_version` (`"session-report-v1"`), `session_id`, `device_serial`, `format`, `window`, `streams[]` (nome, tipo, frequenza, campioni, unità), `decimation`, `series` (in v1 **vuota**: le forme d'onda restano nel file FIT/XDF), `metrics`, `events[]`, `quality`, `raw_ref` (`path` relativo, `sha256`, `size_bytes`). Il report **non include ancora i risultati dei job**: `metrics` e `events` derivati dai job sono vuoti finché non si decide dove memorizzarli.

Le waveform complete non sono embeddate: si vedono in Averyn (livello L1R), non qui.

## Chi produce cosa

L'SDK `synapse` è il layer device (`discover`, `info`, `record` — sintetico o da un pod BLE —, `inspect`): non esporta in FIT e non indicizza. L'indicizzazione del catalogo, il SessionReport v1 e l'export XDF → FIT con HRV stanno nel pipeline host (`synapse-sessions index`, `synapse-report`, `synapse-export`).

## Consenso e privacy

Il Data Plane è stateless e non gestisce identità: il consenso (HRV, sonno, stress, qualità segnale, esportazione raw, personalizzazione, condivisione ricerca) è gestito da Averyn (system of record), che ha gli scope `signal_quality` e `stress_monitoring` richiesti dall'integrazione L1 (aggiunti in MVP-1.5). Il worker non riceve mai identificativi diretti dell'utente (`job_contract.py`).

## Versioning

`fit_developer_fields.json` (id immutabili; il *significato* dell'enum del sonno è cambiato in MVP-1.3, nessun consumatore noto lo leggeva), `worker_job_result.json`, `session_report.json`, GATT v1 (congelato) e GATT v2. I drift sono rilevati da `tools/check_interfaces.py` e `tools/generate_contracts.py --check`.
