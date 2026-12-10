# Il manuale del collaboratore tester — SYNAPSE-24

**Versione:** bozza approvata a parole il 26/11/2026.
**Destinatario:** una persona con profilo tecnico che si occupa di prove pratiche, non di scrivere firmware.
**Disponibilità prevista:** 4-6 ore a settimana, in laboratorio.
**Permessi:** puoi eseguire test, compilare report e documenti, aprire issue. **Non** modifichi firmware, Kconfig o file di configurazione tracciati da Git.

Questo manuale spiega **cosa fare, in che ordine e come capire se è andata bene**. Non devi conoscere il C o ESP-IDF: trovi i comandi già scritti e, accanto, il significato in parole semplici.

---

## 0. Cinque regole che non si discutono

1. **Elettrodi sul corpo solo con la banda a batteria e USB scollegato.** Prima di indossare gli elettrodi fai sempre flash, calibrazione e lettura dei log. Durante la registrazione guardi solo via Bluetooth, oppure da un portatile a batteria e non in carica.
2. **Il generatore di segnali e gli strumenti alimentati a rete si collegano agli ingressi solo fuori dal corpo.** Mai collegare il generatore a una persona.
3. **Le batterie LiPo si caricano fuori dal corpo, mai incustodite.** Se una cella è gonfia, ammaccata o calda: non usarla.
4. **Nessun nome vero nei dati.** Ogni persona registrata ha un codice tipo `S001`. Il consenso deve essere segnato prima della registrazione.
5. **Se un passo fallisce, ti fermi.** Non "aggiusti al volo" e non cancelli un tentativo andato male: ogni tentativo va segnalato, anche quello rosso.

---

## 1. Preparare il PC (una volta, poi solo ricontrollo)

Scopo: avere un computer che sa compilare il firmware e fare i controlli.

1. Apri PowerShell nella cartella del progetto.
2. Digita, uno alla volta:

```powershell
uv sync --dev
$py="$env:APPDATA\uv\python\cpython-3.12-windows-x86_64-none"
$env:PATH="$py;$py\Scripts;$env:PATH"
. "$env:USERPROFILE\esp\esp-idf\export.ps1"
uv run python tools/check_toolchain.py
```

3. Vuoi vedere scritto **READY**. Se vedi **BLOCKED**, non andare avanti: significa che l'ambiente ESP-IDF non è attivo in quella finestra.
4. Controlla che il contratto sia pulito:

```powershell
uv run python tools/check_contract.py
uv run python tools/generate_contracts.py --check
```

**Criterio di successo:** i due comandi finiscono senza errori. In caso di errore, non correggi i file: apri una issue con il messaggio esatto.

Nota: il gate completo su questa macchina Windows può esaurire la memoria. La prova verde di riferimento è quella eseguita su Linux dal server. Tu la usi come verità, non devi ripeterla sul PC.

5. Installa **nRF Connect** (Android o iOS, gratis): serve per vedere il servizio di ricerca e le caratteristiche (§4) e per scoprire l'indirizzo BLE della banda. Senza app non puoi compilare T02/T03.
6. Scopri la porta seriale reale invece di dare per scontato `COM3`: apri `Gerenciador de Dispositivos`/Device Manager, oppure esegui
   `uv run python -m serial.tools.list_ports`. Sostituisci `COM3` in tutti i comandi con la porta trovata.
7. Installa **LabRecorderCLI**: upstream distribuisce uno ZIP (`LabRecorder-1.18.1-Win_x86_64.zip`), non un installer. Scaricalo da <https://github.com/labstreaminglayer/App-LabRecorder/releases> ed estrailo in `C:\Program Files\LabRecorder\`, così che esista `C:\Program Files\LabRecorder\LabRecorderCLI.exe` (il primo percorso cercato da `src/synapse24/utils/labrecorder.py`). Installa il **Visual C++ Redistributable** se richiesto. Se lo estrai altrove il soak non trova l'eseguibile, a meno che non imposti `SYNAPSE_LABRECORDER_CLI` sul `.exe`.
8. Tieni a portata di mano il **log di fabbrica** della banda: il firmware stampa sempre `I2C scan: 0x.. answers`, ma il test T03 richiede un log fresco. Salva l'output del comando successivo in `data/live_validation/boot_<data>.log`.

---

## 2. Controllare il kit appena arriva (incoming inspection)

Prima di dare corrente, controlla fisicamente ogni pezzo. Segna ogni riga con OK o KO.

| # | Cosa controlli | Come | Criterio |
|---|---|---|---|
| 1 | ESP32-S3 | Leggi la scritta sul chip/modulo | Deve essere **N8R8** (8 MB flash + 8 MB PSRAM). Se è N16R8V, è sbagliato: fermati |
| 2 | Seconda ESP32 | Stessa verifica | Serve per il test di sincronizzazione a due pod |
| 3 | Cavi USB | Prova a passare dati | Non devono essere "solo carica" |
| 4 | AD8232, MAX30102, ICM-20948 | Controlla i pin e le saldature | Nessun pin piegato, nessun corto visibile |
| 5 | Resistenze e pull-up | Prendi quelle da 1 % | Servono per il partitore del gain e le pull-up I²C da 4,7 kΩ |
| 6 | Batterie | Misura la tensione col multimetro | 500 mAh per il banco, 1000+ mAh per il soak |
| 7 | INA219 | Controlla l'indirizzo 0x40 e lo shunt 0,1 Ω | Deve rispondere sull'I²C |
| 8 | Elettrodi | Confezione integra | Monouso, pelle integra |

Prima di alimentare: con il multimetro verifica che **3V3 non sia in corto con GND** e che i pin usati siano quelli giusti: SDA **8**, SCL **9**, ECG **1**, INT PPG **5**, INT IMU **6**, lead-off **15**, sync **10**. Non usare mai i GPIO 26-37: su questa scheda sono flash e PSRAM. T03 verifica dal log `answers` quali indirizzi I²C rispondono, non il pin map: il controllo dei pin col multimetro è tuo, ed è il motivo di questa riga.

Dove scriverlo: la tabella con OK/KO in `data/live_validation/incoming_<data>.json`. I **valori misurati** che T01 deve poter controllare vanno invece in `data/live_validation/incoming_observations.json` (percorso alternabile con la variabile d'ambiente `SYNAPSE_INCOMING_OBSERVATIONS`):

```json
{
  "n8r8_marking": "ESP32-S3-WROOM-1 N8R8",
  "n8r8_photo": "data/live_validation/incoming_<data>/n8r8.jpg",
  "v3v3_gnd_ohms": 120000,
  "meter_id": "DMM-17",
  "battery_voltages_v": [3.9, 4.05],
  "ina219_0x40_source": "T03: 0x40 answers"
}
```

Senza questi valori (o senza `--verified-by`) T01 è FAIL: un nome da solo non è una misura. La tensione di ogni cella deve essere tra **3,6 e 4,2 V**; una resistenza 3V3/GND bassa è un corto e fa fallire la riga.

---

## 3. Primo avvio della banda

1. Cancella la configurazione vecchia:

```powershell
Remove-Item firmware\esp32_band\sdkconfig -ErrorAction SilentlyContinue
Remove-Item firmware\esp32_band\sdkconfig.old -ErrorAction SilentlyContinue
```

Perché: un `sdkconfig` vecchio conserva valori vecchi (ad esempio il gain). È la trappola più comune.

2. Fai il flash della versione `band-bench` (è `band-core` con la shell di fabbrica già accesa: non devi usare `menuconfig`):

```powershell
uv run python scripts/build_and_flash_firmware.py --variant band-bench --port COM3 --clean --monitor
```

   Il `--monitor` apre `idf.py monitor` e tiene occupata la porta: **chiudi il monitor (Ctrl+]) prima di qualunque comando successivo** che usa `--port COM3` (calibrazione, factory dump). Se l'IMU è cablata con AD0 alto (0x69), **è il responsabile a scegliere la variante**: ti consegna la banda già flashata con l'immagine `band-bench-ad0`, che lui compila con `uv run python scripts/build_and_flash_firmware.py --variant band-bench-ad0 --port COM3 --clean --monitor`, e ti dice di impostare nella shell `$env:SYNAPSE_BUILD_VARIANT = "band-bench-ad0"` prima dei comandi di T03 e T04 (altrimenti si aspettano `band-bench` e falliscono). Tu non modifichi `build_variant`, `config/hardware_bringup.yaml`, Kconfig o l'indirizzo nel log: se la boot log dice `0x68` su una scheda AD0-alto, fermati e segnala che è stata flashata l'immagine sbagliata (vedi T03).

3. Nel log devi vedere, nell'ordine:
   - `port 0 up: SDA=8 SCL=9`
   - `Sensors initialized (ECG:500Hz, PPG:50Hz, IMU:50Hz) [band-bench]`
   - `research service registered`
   - `Entering main loop`

   La riga deve dire **`[band-bench]`**: il log stampa la variante davvero compilata. Una riga `[band-core]` significa immagine vecchia o sbagliata: fermati, cancella `sdkconfig` e rifai il flash con `--variant band-bench` (non basta `menuconfig`).

4. Chiedi alla banda il suo record (la modalità factory è già attiva in `band-bench`):

```powershell
uv run python scripts/factory_calibrate.py --port COM3 --dump
```

**Criterio:** la risposta deve contenere un seriale `SYN-` seguito da 12 caratteri esadecimali, e deve essere **lo stesso** che vedi nel log `SYNAPSE_ID` e nella characteristic DIS `2A25`. Se il seriale è vuoto, è un bug: fermati e segnalalo. Non provare a scriverlo a mano.

Il factory test (`FACTORY RESULT: PASS`) deve durare circa 13 secondi e non mostrare righe `[FAIL]`.

---

## 4. Configurare e calibrare i sensori

Ci sono tre livelli. Non confonderli:

- **Contratto**: `config/hardware.yaml` fissa rate, range, ODR, pin e UUID. Questi valori sono compilati nel firmware e **non** si cambiano da USB o BLE durante una prova.
- **Default di fabbrica**: i valori compilati per i campi per-unità (gain 1100, LED `1F,1F`, IMU 8 g / 500 dps).
- **Profilo per unità**: il record dentro la banda con i valori misurati davvero per quella unità: gain, correnti LED, bias IMU e capacità della cella.

La regola è: **si misura, si scrive nel record, si verifica che la banda legga lo stesso valore**. Scrittura e verifica sono due passi distinti:

```powershell
# 1. Scrittura USB: crea il record host con provenance completa (prima di ogni scrittura BLE)
uv run python scripts/factory_calibrate.py --port COM3 --gain-json data/calibration/gain.json --led 1F,1F --operator "A. Brillo" --instrument "GEN-42" --fw "v1.0.0" --uncertainty 5 --battery 1000 --reboot
```

**PREFLIGHT — prima di scrivere via BLE, associa la banda nel sistema operativo** (impostazioni Bluetooth del PC → "Pair"/"Aggiungi dispositivo"). La characteristic del device-config è marcata `WRITE_ENC`: senza pairing il client BLE non può scriverla. Controlla che la banda risulti "pairata" nelle impostazioni, poi esegui il comando. **Se la scrittura fallisce con errore di pairing/autenticazione** (per esempio `NotPairedError`, "Insufficient Authentication" o errore ATT `0x05`), fermati: non modificare config e non rifare il flash; associa la banda su *questo* host e *questo* adapter, poi ripeti. Il firmware usa Just Works (`sm_mitm = 0`) e **nessun bonding** (`sm_bonding = 0`, nessun key store): l'associazione vale per quella connessione, quindi ripetila su ogni host o adapter che scrive il profilo. **Il firmware non riporta né verifica lo stato di cifratura del link**: un `verify` verde prova il record NVS, non una proprietà di sicurezza. Just Works protegge da un ascoltatore passivo, ma non è protezione MITM: non descrivere questa configurazione come una postura di sicurezza definitiva (vedi `../../compliance/PRIVACY.md`).

```powershell
# 2. Profilo BLE: ammesso solo su unita gia calibrata via USB, dopo il pairing dell'OS
uv run python scripts/device_profile.py example > profilo.json
uv run python scripts/device_profile.py configure SYN-A1B2C3D4E5F6 --address AA:BB:CC:DD:EE:FF --profile profilo.json
# riavvia la banda, poi:
uv run python scripts/device_profile.py verify SYN-A1B2C3D4E5F6 --address AA:BB:CC:DD:EE:FF
```

`example` stampa il template su stdout: redirigilo in `profilo.json` come mostrato, poi modifica i valori. `configure` scrive il profilo in modo atomico e rifiuta la scrittura se anche un solo campo letto indietro non corrisponde, ma **non commetta più il record host**: dopo la scrittura la banda deve essere **riavviata** (`pending_reboot: 1` nel readback) e poi devi eseguire `verify`. È `verify` — non `configure` — a confrontare il readback con il contratto e a committare `data/calibration/<seriale>.json` (fuori da Git). Senza un `verify` verde dopo il riavvio, il record locale non esiste e la prova non è valida.

Una scrittura BLE di valori per-unità è ammessa solo se esiste già un record calibrato via USB con **provenance completa** (seriale, operatore, strumento, incertezza, versione firmware): la BLE applica quel record, non lo inventa. Il campo `feature_rate_hz` è **solo di sessione**: non viene persistito nel record.

### 4.1 Gain ECG

1. Fuori dal corpo, collega il generatore all'ingresso: **imposta il generatore a 1 Vpp**, sinusoide a 10 Hz; il **partitore 1000:1 porta 1 mVpp agli elettrodi** (resistenze all'1 %). Non impostare il generatore a 1 mVpp: dopo il partitore sarebbero 1 µVpp.
2. Registra **tre** capture da 60 secondi con il validatore, una dopo l'altra, senza cambiare nulla.
3. Calcola:

```powershell
uv run python scripts/g1_measure.py gain <xdf1> <xdf2> <xdf3> --freq 10 --applied-mvpp 1 --configured-gain <valore-attuale> --verified-by "<verificatore>" > data/calibration/gain.json
```

 `--applied-mvpp 1` è il segnale **agli elettrodi** (1 mVpp), non quello letto sul generatore (1 Vpp, dopo il partitore 1000:1): passa `1`, non `1000`. Lo strumento stampa JSON su stdout: reindirizzalo esattamente come sopra in `data/calibration/gain.json`, lo stesso unico file che passi a `factory_calibrate.py --gain-json` nel passo 1.

 Il `<valore-attuale>` è il gain che la banda sta usando adesso (quello del record, se già calibrata, altrimenti 1100). Se lo lasci fuori e la banda è già calibrata, il numero sarà sbagliato. L'incertezza da registrare è sempre `--uncertainty 5` (±5 %), come nel passo 1.

**Criterio:** tre misure consecutive devono concordare entro il **5 %**. Un valore fino a ±15 % dal nominale 1100 è accettato ma va annotato; oltre il doppio significa cablaggio o Kconfig sbagliato. Lo strumento scrive anche `evidence/T15_*.json` firmato con gli hash dei tre capture: con un solo capture lo stato è FAIL perché la ripetibilità non è provata.

Nota: l'XDF ECG scritto dal validatore è ora in **µV**, coerente con `g1_measure.py`: non convertire di nuovo i campioni prima di calcolare il gain.

### 4.2 Corrente LED del PPG

1. Con la banda ferma sul tavolo, prova le coppie di corrente una alla volta (per esempio `1A,1A`, `1F,1F`, `24,24`).
2. Per ogni coppia registra 30 secondi e annota SQI e perfusion index.
3. Scegli la coppia con il miglior compromesso tra qualità e consumo.
4. Scrivila nel record:

```powershell
uv run python scripts/factory_calibrate.py --port COM3 --led 1F,1F --operator "Il tuo nome" --instrument "GEN-42" --fw "v1.0.0" --uncertainty 5 --battery 1000 --reboot
```

**Importante:** il primo record deve avere **provenance completa** (operatore, strumento, versione firmware, incertezza, capacità della cella). Il comando la rifiuta se manca anche solo un campo: il firmware infatti permette le scritture BLE solo su un record calibrato via USB con provenance completa (`cal_has_provenance()`). Dopo il primo record, le sole coppie LED possono essere aggiornate anche con `--led` da solo.

**Criterio:** la misura con la corrente scelta deve restare stabile per almeno 30 secondi consecutivi.

### 4.3 Bias IMU

1. Metti la banda **piatta su un tavolo fermo, con l'asse Z verso l'alto**, senza muoverla, per 10 secondi. L'orientamento conta: `calibrate_imu.py` sottrae 1 g sull'asse di gravità (`--gravity-axis`, predefinito `z`), quindi se la banda è su un lato il bias calcolato è sbagliato.
2. Esegui `uv run python scripts/calibrate_imu.py <xdf> --duration 10 --gravity-axis z > imu.json`.
3. Scrivi i valori nel record con `factory_calibrate.py --imu-json imu.json`.

**Criterio:** la banda ferma e piatta deve leggere circa 1 g sull'asse Z (prima della sottrazione) e valori prossimi a zero sugli altri assi; il JSON risultante ha `accel_bias_mg` vicino a `[0, 0, 0]`.

### 4.4 Chiusura della calibrazione

Ogni volta che salvi, ricontrolla:

```powershell
uv run python scripts/factory_calibrate.py --port COM3 --dump
```

**Criterio:** seriale corretto (derivato dal MAC, non scritto a mano), data, operatore, strumento (`--instrument`), versione firmware (`--fw`, **max 16 caratteri**: il comando rifiuta un valore più lungo invece di troncarlo silenziosamente, perché la banda ha un buffer fisso), incertezza del gain (`--uncertainty 5` = ±5 %), rumore ECG (`--noise-uv`) e capacità reale della cella (`--battery 1000`). Provenance e capacità sono campi diversi: `cal_has_provenance()` del firmware richiede seriale, data, operatore, strumento, versione firmware e incertezza; la capacità è un dato per-unità del record ma non fa parte di quella verifica. Il file finisce in `data/calibration/<seriale>.json`, fuori da Git. La capacità deve corrispondere a `hardware_bringup.yaml`: se la cella è diversa, il gate di configurazione va in FAIL, non va "aggiustato" il contratto a mano.

---

## 5. Matrice dei test da eseguire

Ogni test ha un ID. Quando lo esegui, salva l'esito in `evidence/<ID>.json`. T05, T11, T12 e T13 richiedono sempre `--manifest` (umano o bench) **e** `--calibration-record <seriale>.transport.json`: senza manifest non parte la registrazione, senza il bundle firmato la riga è FAIL. T13 e T04b hanno un comando dedicato nel `bench_suite.py`, non si chiudono con un report T05 già verde.

| ID | Test | Comando / azione | Criterio di passaggio |
|---|---|---|---|
| T01 | Controllo kit | `bench_suite.py incoming --verified-by "nome verificatore"` + tabella del paragrafo 2 | Toolchain e contratto verdi e **quattro righe manuali con valori** (marking N8R8 + foto, 3V3/GND in ohm + `meter_id`, tensioni celle 3,6–4,2 V, 0x40 via T03) nel file `incoming_observations.json`, firmate con `--verified-by`. Il pin map non è una riga manuale: lo prova T03. Senza valori o firma T01 è FAIL |
| T02 | Identità e record | `bench_suite.py factory --port COM3 --address AA:BB:CC:DD:EE:FF` | Seriale `SYN-` + 12 hex, uguale al log **e alla characteristic DIS `2A25` letta via BLE** |
| T03 | I²C scan | `bench_suite.py sensors --port COM3 --log boot.log` | **Log fresco** con righe `answers` per 0x57, **0x68 o 0x69** (IMU, AD0 basso/alto), 0x40; la variante flashata deve essere coerente con l'indirizzo (`band-bench` → 0x68, `band-bench-ad0` → 0x69) |
| T04 | Configurazione flashed | `validate_phase1_entry.py --live-hardware …` | Ogni campo uguale al contratto; un campo mancante è FAIL |
| T05 | Streaming 60 s | `bench_suite.py stream --live --manifest <bench.json> --calibration-record <seriale>.transport.json` | Report fresco legato al seriale del manifest e all'hash dell'artifact, zero frame persi, XDF valido; senza bundle di calibrazione la riga è FAIL; se passi `--bench-values`, serve anche `--verified-by` |
| T06 | Qualità PPG | Stesso run | SQI ≥ 0,3 e MAP ≤ 0,5 per oltre 30 s |
| T07 | Frequenza cardiaca | Run con manifest **umano** + conteggio del polso | Errore medio ≤ 2 bpm |
| T08 | RMSSD | Confronto con reference NeuroKit2 | **INVESTIGATIONAL** (MVP-2.14): il report conserva il valore misurato, la soglia di 5 ms e lo stato FAIL/PASS; un FAIL è investigativo e **non blocca G1**. `hr_accuracy` resta obbligatorio |
| T09 | Potenza INA219 | `g1_measure.py ina219 --voltage-v <V> --resistance-ohm <R> --current-with-load-ma <I₁> --current-without-load-ma <I₀> --verified-by "<nome>"` | Lo strumento calcola `1000 × V / R` mA e verifica che `I₁ − I₀` sia entro ±5 %; scrive `evidence/T09_*.json` firmato. `--bench-values` non si usa qui |
| T10 | Sync a due pod | `bench_suite.py sync --pods a.xdf b.xdf` | **Almeno 30 min di sovrapposizione**, correlazione ≥ 0,7 e residuo ≤ 10 ms (soglia da `sync.tier_budgets.T0`) |
| T11 | Gate report | `bench_suite.py g1-report --live --manifest <manifest.json> --calibration-record <seriale>.transport.json` | Report fresco, `rehearsal: false`, PASS/FAIL esplicito, `duration` richiesta uguale a quella del report. **Non usarlo dopo il soak**: `--duration 21600` senza `--soak` è rifiutato e nessun comando live sovrascrive un report LabRecorderCLI non-rehearsal; T12 è il solo modo di chiudere il soak. **Senza `--manifest` scrive un'evidenza FAIL, non si arresta** |
| T12 | Soak 6 ore | `bench_suite.py soak --live --manifest <manifest.json> --duration 21600 --calibration-record <seriale>.transport.json` con LabRecorderCLI | Report fresco, `rehearsal: false`, `duration_s == 21600` e **`elapsed_s >= 21600`** misurato, artifact da **LabRecorderCLI** con file esistente e SHA-256 a 64 cifre esadecimali, zero drop, XDF monotono |
| T13 | Finestra 30 min senza drop | `bench_suite.py drops-window --live --manifest <bench.json> --calibration-record <seriale>.transport.json` (predefinito 1800 s; vale anche una finestra live più lunga) | Report fresco, `rehearsal: false`, live, **`duration_s >= 1800` e `elapsed_s >= 1800` misurato**, zero frame persi, zero byte `dropped` e zero drop XDF, gate `research_stream_zero_loss` e `xdf_zero_drop` PASS. Un report verde di 60 s non chiude la riga |
| T04b | Readback configurazione completo | `bench_suite.py config-readback --serial <seriale> --address <indirizzo-ble> [--log boot.log \| --expected-variant <variante>]` | Al massimo tre tentativi, tutti registrati; l'ultimo oggetto JSON si parse, contiene tutte le chiavi del contratto, è lungo almeno 256 byte con SHA-256 registrato, `cal_serial` uguale al seriale richiesto, seriale non nullo. `build_variant` uguale a quello **effettivamente flashed**: predefinito `bringup.firmware.build_variant`, oppure letto da un `--log` fresco, oppure passato esplicitamente con `--expected-variant` (la fonte è nell'evidenza). Una band AD0-alto con `band-bench-ad0` passa; la stessa con `band-bench` fallisce. **È solo un harness**: prova il parse lato host; il long-read NimBLE reale si chiude solo con la scheda |
| T14 | Rumore ECG (benchmark, non blocca G1) | `g1_measure.py noise <xdf> --verified-by "<verificatore>"` | `evidence/T14_*.json` firmato con hash del capture, `true_noise_uv == std_uv` e PASS se std ≤ 30 µV; exit 0 su PASS, 1 su FAIL |
| T15 | Gain ECG (benchmark, non blocca G1) | `g1_measure.py gain <xdf1> <xdf2> <xdf3> --freq 10 --applied-mvpp 1 --configured-gain <gain> --verified-by "<verificatore>"` | `evidence/T15_*.json` firmato con tre hash e tre `gain_measured`; PASS se concordano entro il 5 %, sono entro il 15 % da 1100 e entro 2×; con un solo capture è FAIL; exit 0/1 |

Quando hai tutte le evidenze, esegui `uv run python scripts/g1_acceptance.py`: stampa `G1: PASS` o `G1: FAIL` con la lista delle righe mancanti o rosse. È un comando solo locale: non misura nulla e non può chiudere una riga al posto tuo.

Le quattro righe manuali di T01 (con i valori misurati) e le righe misurate a mano (T07 e le due correnti di `--bench-values`) le compili tu; io le verifico e aggiungo `--verified-by` nel report: il nome del verificatore resta nello storico del run. T09 usa invece il comando `g1_measure.py ina219` con il suo `--verified-by`, non `--bench-values`. Il pin map non va firmato a mano: la riga `answers` del log di avvio la prova in T03.

---

## 6. Registrare una sessione con una persona

1. Chiedi il consenso e assegna un codice: `S001`, `S002`, ... Non scrivere mai il nome vero.
2. Compila `data/sessions/<data>/manifest.json` con `"kind": "human"`, codice soggetto (`S001`…), `"consent": true`, condizione (seduto / in movimento), seriale banda, operatore, data. Senza `kind` il manifest è comunque umano, ma scriverlo esplicitamente evita errori. Esempio reale di struttura (valori da sostituire con quelli della sessione):

```json
{
  "kind": "human",
  "subject_id": "S001",
  "consent": true,
  "condition": "seated, still",
  "device_serial": "SYN-A1B2C3D4E5F6",
  "operator": "nome operatore",
  "date": "2026-11-27"
}
```

   Il `subject_id` è sempre un codice `S###`: **nessun nome vero nei dati**, né qui, né in `source_id`, né nelle issue.
   Per T07/T08 prepara anche l'overlay di sessione (fuori da Git, `data/sessions/<data>/session_overrides.yaml`):

   ```yaml
   validation:
     manual_hr_bpm: 68        # conteggio del polso, firmato
     ground_truth_ecg_path: r_peaks.npz   # percorso relativo a questo file
     verified_by: "nome verificatore"
   ```

   Non modificare `config/hardware_bringup.yaml`: è tracciato da Git e il tuo ruolo non lo consente. L'overlay accetta **solo** queste tre chiavi; un tentativo di cambiare rate, pin o gate viene rifiutato.
3. Collega gli elettrodi: RA vicino al gomito, LA vicino al polso, RL su una parte ossea. Pelle pulita e asciutta.
4. **Stacca l'USB.**
5. Avvia:

```powershell
uv run python scripts/validate_phase1_entry.py --live-hardware --manifest data/sessions/<data>/manifest.json --config config/hardware_bringup.yaml --duration 60 --session-overrides data/sessions/<data>/session_overrides.yaml
```

6. Alla fine controlla:
   - il file XDF esiste e ha `sha256`;
   - il gate report ha `rehearsal: false`;
   - `device_serial` è il seriale della banda;
   - nessun `source_id` contiene il nome della persona.

Se il soggetto si sente a disagio o la pelle si arrossa: fermati, togli gli elettrodi, segnala.

---

## 6b. Prove da banco (senza persona)

Le righe di calibrazione e il controllo INA219 si fanno con elettrodi cortocircuitati o un carico noto: **non c'è nessun soggetto e nessun consenso da dichiarare**. Usa un manifest dedicato:

```json
{
  "kind": "bench",
  "condition": "shorted input, off body",
  "device_serial": "SYN-A1B2C3D4E5F6",
  "operator": "nome operatore",
  "date": "2026-11-27"
}
```

Salvalo in `data/bench/manifest.json` e passalo a `bench_suite.py stream --live --manifest data/bench/manifest.json`. I file XDF finiscono in `data/bench/`, mai nell'albero delle sessioni umane. I gate T07/T08 (che richiedono un riferimento umano) risultano `N/A` dichiarato: non è un pass gratuito, ma non può nemmeno far fallire una prova tecnica.

Se durante la prova misuri a mano corrente a riposo e corrente media in streaming, scrivi un file JSON con `{"idle_current_ma": 83.2, "tier0_avg_current_ma": 141.5}` e passalo con `--bench-values <file>` insieme a `--verified-by "nome verificatore"`. Il validatore accetta solo queste due chiavi numeriche, rifiuta il comando se manca il verificatore, e i valori restano nello storico del run.

---

## 7. Il soak di 6 ore

Serve per provare il clock, la radio e la batteria per davvero.

- Usa la batteria da **1000+ mAh**, non quella da 500.
- Serve LabRecorderCLI installato e avviato: è lui il solo scrittore del file.
- Comando: usa `bench_suite.py`, non il solo validatore: è lui a scrivere `evidence/T12_*.json`. Il validatore da solo non produce l'evidenza T12.

```powershell
uv run python scripts/bench_suite.py soak --live --manifest data/sessions/<data>/manifest.json --duration 21600 --calibration-record data/calibration/<seriale>.transport.json
```

Con 4-6 ore a settimana non puoi stare presente per sei ore di fila: fai l'avvio insieme a me, poi fissiamo un controllo a metà e la verifica finale. **Non** usare `--soak-rehearsal` come prova: è solo una prova del meccanismo e il suo report è marcato `rehearsal: true`.

**Criterio:** zero frame persi, XDF con timestamp monotone. Usa `bench_suite.py soak --live --manifest ... --duration 21600`: l'evidenza T12 richiede un report fresco (`run_id` diverso da quello precedente), `rehearsal: false`, **`duration_s == 21600`** e **`elapsed_s >= 21600`** misurato dal validatore (non solo la durata richiesta), e come sorgente dell'artifact **LabRecorderCLI** (non lo spool sintetico, non un XDF ricostruito dal recorder interno). La batteria va dimensionata *prima* della corsa (cella 1000+ mAh): il controllo non verifica un "batteria sufficiente" a fine prova, quindi non dichiararlo come gate.

---

## 8. Come segnalare un difetto

Apri una issue con questo schema:

```
Titolo: [T05] drop di sequenza con banda SYN-XXXXXXXXXXXX

ID test: T05
Seriale banda: SYN-XXXXXXXXXXXX
Firmware/build: <hash o versione>
Config usata: config/hardware_bringup.yaml
Comando esatto: <copia il comando>
Risultato atteso: zero drop
Risultato visto: 17 drop in 60 s
Evidence: evidence/T05_<timestamp>.json
Log: <incolla le righe utili>
Foto: <se serve>
Tentativi: 1/3, 2/3, 3/3
```

Non scrivere dati della persona nella issue.

---

## 9. Cosa significa "task chiuso"

Un compito è finito solo se:

- [ ] ha un ID test;
- [ ] esiste il file di evidenza corrispondente;
- [ ] il gate report dice PASS o FAIL esplicitamente (no N/A su una prova live);
- [ ] è collegata una issue, anche se il risultato è verde;
- [ ] io ho aggiunto `verified_by`;
- [ ] lo stato del gate corrispondente in `STATUS.md` è aggiornato (lì non c'è una tabella T01–T13, ma la tabella dei gate G0–G3 e le evidenze richiamate).

Un tentativo fallito **non** si cancella: si segnala e si ripete.

---

## 10. Routine settimanale

- **Lunedì:** controllo che PC e contratto siano puliti; leggo `STATUS.md`.
- **Martedì:** test T01-T04 (kit, factory, I²C, configurazione).
- **Mercoledì:** test T05-T09 (streaming, qualità, HR, RMSSD, potenza).
- **Giovedì:** calibrazione, T13 (finestra 30 min) e T04b (readback completo), poi ripetizione dei test andati male.
- **Venerdì:** scrivo il report, aggiorno le evidenze, preparo le issue del lunedì dopo.

---

## Appendice A — Parole che incontrerai

- **XDF**: il file che contiene tutti i segnali registrati, con i tempi.
- **LSL**: il sistema che fa arrivare i segnali al PC con orari affidabili.
- **BLE / GATT**: il Bluetooth usato dalla banda per parlare col PC.
- **NVS**: la piccola memoria della banda dove sta la calibrazione.
- **sdkconfig**: il file di configurazione generato quando compili; vecchio = valori vecchi.
- **Gate**: un controllo con un risultato preciso: PASS, FAIL o N/A.
- **Seriale**: l'identificativo unico della banda, `SYN-` + 12 caratteri.
- **Drop**: un pezzo di dati perso. "Zero drop" è il requisito.

## Appendice B — Cose da non fare mai

- Fare flash o calibrazione con gli elettrodi addosso.
- Cancellare o riscrivere un gate report precedente.
- Cambiare `hardware.yaml` per "far passare" una misura.
- Scrivere il nome di una persona in `source_id`, log o issue.
- Modificare Kconfig a mano per provare un valore: si cambia il contratto e si ricompila.
- Usare `--soak-rehearsal` come se fosse un soak reale.
- Andare avanti dopo un `[FAIL]` senza averlo segnalato.
