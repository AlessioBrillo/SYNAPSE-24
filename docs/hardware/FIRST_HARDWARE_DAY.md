# Dal nulla alla prima misura reale (guida per chi parte senza hardware)

Complementa, non sostituisce, `PROCUREMENT.md` (cosa comprare, ~190 €: includere caricabatterie JST-PH, dongle BLE, alcol isopropilico e resistenze all'1 %) e `BRINGUP_SOP.md` (cablaggio, flash, misure). Qui c'è solo ciò che quei due documenti **presuppongono** e che a oggi manca, nell'ordine in cui serve. Stato delle prove senza hardware: `docs/increments/MVP1_8_REAL_SIGNAL.md`.

## 0. Sicurezza (leggi prima di appoggiare un elettrodo)

Regole complete in `BRINGUP_SOP.md`, sezione *Safety*. In breve: **elettrodi sul corpo solo con la band a batteria LiPo e USB scollegato**; flash, configurazione e log si fanno *prima* di indossarla; durante l'uso sul corpo il monitoraggio avviene solo via BLE (o da un portatile a batteria, non in carica); il generatore di segnali e qualsiasi strumento a rete si collegano agli ingressi **solo fuori dal corpo**; LiPo caricata fuori dal corpo e mai incustodita, mai una cella gonfia o ammaccata; elettrodi monouso su pelle integra, tolti al primo arrossamento. La rig è un prototipo di ricerca, non un dispositivo medico, e non ha isolamento galvanico.

## 1. Cosa manca rispetto a PROCUREMENT.md

PROCUREMENT non ha righe d'acquisto per gli strumenti (multimetro, power meter, generatore): è debito dichiarato in MVP-2.21. Senza strumenti:

| Serve per | Cosa | Costo indicativo | Bloccante? |
|---|---|---|---|
| Righe 1-2 (corrente a riposo e in streaming) | **USB power meter** in linea (al posto dell'alimentatore da banco). L'INA219 del kit misura già la corrente durante la registrazione | ~10 € | No: c'è già l'INA219 |
| Cablaggio e INA219 (carico noto, §0 e §4a della SOP) | **Multimetro** con scala mA | 15-25 € | Sì, per verificare l'INA219 e i collegamenti |
| §4a.2 gain AD8232 (1 Vpp al generatore → 1 mVpp agli elettrodi, 10 Hz) | Un **generatore di segnali** (modulo DDS da banco) impostato a 1 Vpp, più partitore 1000:1 con resistenze all'1 % (es. 10 kΩ + 10 Ω) | ~30-40 € | **No** per G1: la catena funziona con il gain nominale. Senza questa misura gli µV dell'ECG restano "non calibrati" (vedi §5) |
| Rumore AD8232 (§4a.1) | Nulla: ingresso in corto con un filo | 0 € | No |
| Oscilloscopio | Nessuna riga della tabella G1 lo richiede | n.d. | No |
| Telefono | App **nRF Connect** (Android o iOS) per vedere i servizi BLE | gratis | Sì |
| PC | Radio BLE in ruolo *central*. Il blocco incontrato in MVP-1.7 riguarda solo il ruolo *periferico*; il PC come *central* con `bleak` non è stato provato con questo client | già ce l'hai | Da verificare (§2) |

Note sulla lista di PROCUREMENT:
- **ICM-20948 è fuori produzione**: PROCUREMENT riporta l'ultima spedizione al 30 ottobre 2026, già passata. Ne servono 3 (uno per pod, perché T10 usa l'accelerometro di entrambi, più uno di scorta): ordinali subito e accetta cloni/stock di distributori. Se non si trovano, il resto del kit funziona (ECG e PPG non dipendono dall'IMU), ma il test pod↔pod (riga 8) usa l'ACC.
- Kit resistenze (riga 11): prendi anche resistenze **all'1 %** per il partitore.
- ESP32-S3 **N8R8** (WROOM-1), **non** N16R8V: lo dice PROCUREMENT.
- **Regolatore buck-boost 3,3 V** (riga 18), uno per pod: senza, la band non può stare a batteria in modo corretto (4,2 V sul pin 3V3 sono fuori specifica). Cablaggio in `BRINGUP_SOP.md` §0.
- Un Mac non serve per G1: serve solo per compilare iOS.

## 2. Da fare adesso, senza hardware

1. **Toolchain.** Su questa macchina ESP-IDF v5.5.5 è già installato in `~/esp/esp-idf`. `export.ps1` usa il Python di default della shell: con il 3.14 di sistema fallisce ("python_env idf5.5_py3.14_env not found"), l'ambiente installato è `idf5.5_py3.12_env`. In PowerShell, in ogni nuova shell: `$py="$env:APPDATA\uv\python\cpython-3.12-windows-x86_64-none"; $env:PATH="$py;$py\Scripts;$env:PATH"; . "$env:USERPROFILE\esp\esp-idf\export.ps1"`, poi `uv run python tools/check_toolchain.py` (verificato il 2026-11-12: READY).
2. **Impostazione vecchia del gain (trappola, già risolta qui; vale anche per ogni nuova compilazione: `rm -f firmware/esp32_band/sdkconfig`, ora anche in `BRINGUP_SOP.md` §1).** Il `firmware/esp32_band/sdkconfig` locale (ignorato da git) conteneva `CONFIG_SYNAPSE_ECG_GAIN=600`, mentre il default del Kconfig è `110000` (gain 1100×); ESP-IDF tiene i valori già presenti e non applica il nuovo default, quindi il gain sarebbe stato 6 (600 / 100) invece di 1100 e l'ECG sarebbe uscito ~183× troppo grande. Il 2026-11-12 ho cancellato `sdkconfig`, `sdkconfig.old` e `build/` e ricompilato `band-core` da zero: `SDKCONFIG_DEFAULTS="sdkconfig.defaults.core;sdkconfig.defaults" idf.py set-target esp32s3`, poi `ninja -C build -j2` (i 2 job evitano la memoria esaurita: la macchina ha ~1,5 GB di RAM libera). Esito: `synapse-band.bin` 584 KB, 62 % dello slot da 1,5 MB libero; `sdkconfig` ha `CONFIG_SYNAPSE_ECG_GAIN=110000`, GPS e FIT spenti, RR spento. **Non** ho compilato `band-full` né la variante con RR (le compila la CI). Se cambi profilo o dopo un `git pull` che tocca i `Kconfig`, cancella di nuovo `sdkconfig`: la CI fa lo stesso. La stessa trappola vale per la PSRAM (`SPIRAM_MODE_OCT`, N8R8), per l'MTU preferito (247) e per i blocchi mbuf di NimBLE: un `sdkconfig` vecchio tiene i valori vecchi.
3. **Radio del PC (verificata 2026-11-12).** Una scansione di sola lettura: `uv run python -c "import asyncio, bleak; print(asyncio.run(bleak.BleakScanner.discover(5)))"`. Ha elencato un dispositivo BLE vicino: il PC fa da *central*. Non prova ancora la connessione e le notifiche GATT con la band (serve la scheda o un dongle per la band virtuale).
4. **Il gate senza hardware** (già verde, da rieseguire dopo ogni modifica): `uv run python scripts/validate_phase1_entry.py --config config/hardware_bringup.yaml --dry-run` e `uv run pytest tests/test_sop_end_to_end.py`. Il SOP completo viene eseguito qui su dati sintetici: se non gira qui, non girerà sul banco.

## 3. Il giorno in cui arriva il pacco

Segui `BRINGUP_SOP.md` nell'ordine; i punti dove serve qualcosa in più:

1. **§0 Cablaggio.** Prima di dare corrente controlla col multimetro che nessun pin 3V3 sia in corto con GND e che i GPIO siano quelli della tabella (SDA 8, SCL 9, AD8232 su 1, LO+ 15, INT PPG 5, INT IMU 6, sync 10 solo nel banco a due pod e lasciato scollegato per T10). Non usare GPIO 26-37 (flash SPI e PSRAM ottale della N8R8). Con SDA a riposo il bus deve leggere ~3,3 V: ~1,8 V significa che il breakout MAX30102 tira le pull-up al suo 1,8 V (SOP §0). Cavo sulla porta **UART** della DevKit, non su quella **USB**.
2. **§1 Flash e §2 nRF Connect.** Devono comparire il servizio di ricerca `A1B2C3D4-E5F6-4A7B-8C9D-0E1F2A3B4C70` e le sette caratteristiche. Se manca, il firmware non è quello che credi (`CONFIG_SYNAPSE_FEATURE_RESEARCH_SERVICE`).
3. **§1a Test di fabbrica.** Subito dopo il primo flash riuscito, con la band ferma sul tavolo e **senza elettrodi**: fai il flash con `--variant band-bench` (`uv run python scripts/build_and_flash_firmware.py --variant band-bench --port COM3 --clean --monitor`). In quella variante la modalità factory è già accesa: **non** devi abilitare `CONFIG_SYNAPSE_FACTORY_MODE` in menuconfig, e non c'è niente da rimettare a `n` a prova finita. Leggi `FACTORY RESULT: PASS|FAIL` (circa 13 s). Ogni riga `[FAIL]` dice quale controllo è fallito e con che numero. Se un sensore non parte, anche senza questa modalità il log di avvio elenca gli indirizzi I²C che rispondono. Mai provato su una scheda: i valori d'esempio nel SOP sono illustrativi.
4. **Calibrazione per unità (USB seriale, con `CONFIG_SYNAPSE_FACTORY_MODE=y`).** Il seriale DIS è ora `SYN-` + 12 cifre del MAC completo: segnalo il valore stampato nel log `SYNAPSE_ID` e usalo come `SYNAPSE_FOREARM_SERIAL_ID`. Con la banda collegata via USB:

   `uv run python scripts/factory_calibrate.py --port COM3 --dump`

   Il seriale non si scrive a mano: la banda lo deriva dal MAC e il comando `--dump` deve mostrare lo stesso `SYN-` + 12 cifre del log.

   Dopo la misura del gain (§4a.2) scrivi il valore misurato **nell'NVS della banda**, non solo in Kconfig:

   `uv run python scripts/factory_calibrate.py --port COM3 --gain-json data/calibration/gain.json --led 1F,1F --battery 1000 --instrument GEN-42 --fw 1.0.0 --operator "<nome>" --uncertainty 5 --reboot`

   Il bias IMU si calcola con `scripts/calibrate_imu.py` su 10 s di banda ferma e si passa con `--imu-json`; lo sweep dei LED con `scripts/ppg_sweep.py`.

   Il record finisce in `data/calibration/<serial>.json` (fuori git) e il firmware lo applica al boot. `gain_measured` in `hardware.yaml` resta solo documentazione del valore nominale: il dato che conta è il record NVS. `--dry-run` esercita lo stesso comando senza scheda.
5. **§3 Primo giro.** Scollega l'USB prima di indossare gli elettrodi (sezione 0). Crea un manifest con pseudonimo `S001` e consenso, poi: `uv run python scripts/validate_phase1_entry.py --live-hardware --manifest data/sessions/2026-11-26/manifest.json --config config/hardware_bringup.yaml --duration 60`. Senza `--manifest` il registratore si rifiuta di partire. L'XDF finisce in `data/processed/live_validation/synapse_live_<timestamp>.xdf`; il report corrente in `data/live_validation/gate_report.json`, la copia del tentativo in `gate_report_<run_id>.json` e lo storico in `history.jsonl`.
6. **§4a.1 Rumore.** Cortocircuita RA, LA e RL con un filo (nessun elettrodo sul corpo), registra 60 s con il validatore e poi:
   `uv run python scripts/g1_measure.py noise data/processed/live_validation/synapse_live_<timestamp>.xdf --verified-by "<nome>"`
   Il validatore potrà segnare FAIL sui gate di HR e qualità perché non c'è un battito: è atteso, interessa solo l'XDF. Se il file non viene scritto, registra con LabRecorder (SOP §5).
7. **§4a.2 Gain (opzionale per G1, obbligatorio per il prodotto).** Fuori dal corpo, imposta il generatore a **1 Vpp**, sinusoide a 10 Hz: il **partitore 1000:1** (resistenze all'1 %) porta **1 mVpp agli elettrodi** (RA e LA, con RL a massa del partitore). Non impostare il generatore a 1 mVpp: dopo il partitore sarebbero 1 µVpp. Registra 60 s e poi:
   `New-Item -ItemType Directory -Force data/calibration` e poi
   `uv run python scripts/g1_measure.py gain <xdf1> <xdf2> <xdf3> --freq 10 --applied-mvpp 1 --configured-gain <gain-attualmente-in-uso> --verified-by "<nome>" | Out-File -Encoding utf8 data/calibration/gain.json`
   (in PowerShell 5.1 `>` scriverebbe UTF-16; in bash basta `> data/calibration/gain.json`).
   `--applied-mvpp 1` è il segnale **agli elettrodi** (1 mVpp), non quello letto sul generatore (1 Vpp): passa `1`, non `1000`. `<gain-attualmente-in-uso>` è il gain che la banda sta usando adesso (quello del record NVS, o 1100 se non è ancora calibrata): senza questo valore il numero calcolato è sbagliato. Lo strumento stampa JSON su stdout: reindirizzalo esattamente come sopra in `data/calibration/gain.json`, l'unico percorso usato anche da `factory_calibrate.py --gain-json` (passo 4). Il risultato contiene `gain_measured` e `sdkconfig_ecg_gain`: passa quest'ultimo a `factory_calibrate.py --gain-json`. **Non** serve più ricompilare per ogni unità: il gain misurato vive nel record NVS. `CONFIG_SYNAPSE_ECG_GAIN` resta il default di fabbrica e `ecg_config.gain_measured` in `hardware.yaml` resta documentazione. Lo strumento rifiuta un flusso saturato o senza la sinusoide, invece di dare un numero.
8. **Tabella G1 di PROCUREMENT.** Le righe 3, 4, 8, 9, 11 le scrive il validatore. Solo le righe **1 e 2** (corrente a riposo e in streaming misurate a mano) vanno in un file JSON passato con `--bench-values <file>` insieme a `--verified-by "<nome>"`: il validatore rifiuta qualsiasi altra chiave. Le righe 5 e 6 (HR e RMSSD) non si mettono lì: i riferimenti umani vanno in `validation.manual_hr_bpm` e `validation.ground_truth_ecg_path` di `--session-overrides`, e la firma indipendente **deve** venire da `--verified-by` in riga di comando (un `verified_by` dentro l'overlay non può firmare la propria misura). La riga 7 la calcola il gate di qualità; la 10 è N/A a G1. Usa `--gate-report <percorso>` per tenere un report per ogni tentativo: `gate_report.json` non si scrive mai a mano. HR contro il conteggio manuale (riga 5): 30 s di polso contati con un timer mentre il PPG registra.
9. **Prima accensione: cosa leggere nel log (MVP-2.19, mai provato su scheda).** Nessuna di queste cose è stata osservata: sono i punti in cui il codice dice di aver cambiato comportamento, e la scheda può smentirlo.
   - **Un sensore che smette di rispondere** compare una volta sola come `<sensore>: 50 reads in a row failed (last: ...): its stream has stopped`, e come `<sensore> answers again` quando torna. Il contatore `read_errors` dello Status continua a salire; un buco nella `sequence` (campo `dropped` del frame raw) segna ogni lettura persa. Scollegare SDA di proposito per 2 secondi e ricollegare è il modo più rapido per vederlo.
   - **Bus I2C dopo un timeout:** `transfer timed out: I2C bus reset ...`. Il reset fa già il bus-clear hardware dell'ESP32-S3 (verificato nel sorgente IDF in MVP-2.20, mai su un bus vero): se dopo il reset il bus resta morto, lo slave tiene SDA basso anche così, e serve togliere corrente al sensore.
   - **IMU dopo un warm reset:** premere EN (non staccare l'USB) più volte di fila; l'IMU deve ripartire sempre. Prima della correzione restava morta finché non si toglieva la corrente.
   - **Collisione ECG e batteria sull'ADC1:** `adc_oneshot_read` restituisce `ESP_ERR_TIMEOUT` se l'unità è occupata (letto nel sorgente IDF). Le immagini bench non leggono più l'ADC della batteria (nessun partitore, nessuna collisione); se si monta il partitore e si accende `CONFIG_SYNAPSE_BATTERY_DIVIDER_FITTED`, conta i buchi ECG a 1 Hz sul `dropped`: sono la misura.
   - **Batteria:** con la DevKit su USB il livello batteria deve essere "non disponibile" (BAS silenzioso, `battery = -1` sul POWER), non una percentuale.
   - **Watchdog:** il timeout è 30 s (`CONFIG_ESP_TASK_WDT_TIMEOUT_S`) e sul bench segnala soltanto (`Task watchdog got triggered` con il nome del task); l'immagine product riavvia. Se 30 s sono troppi per decidere che un sensore è appeso, si abbassa dopo aver misurato quanto dura il boot più lungo.
   - **GPS (solo band-full):** da MVP-2.21 la band apre la UART a 9600 baud (default del MAX-M10S), invia un UBX-CFG-VALSET (NAV-PVT a 1 Hz, NMEA spento, UART1 a 115200, solo RAM) a 9600 e di nuovo a 115200, e passa a 115200. Il frame è verificato sull'host (`tests/test_ubx_cfg_host.py`), non su un modulo. Non è nel kit G1.
9b. **Cose nuove di MVP-2.21 da vedere alla prima accensione (mai provate su scheda).**
   - **Shell di calibrazione** (`band-bench`): dopo `SYNAPSE calibration shell ready` scrivi `help` e premi Invio: deve rispondere. Prima di MVP-2.21 la shell usciva subito (nessun driver UART) e `factory_calibrate.py` non poteva calibrare nessuna unità.
   - **Nessuna perdita al boot:** il primo Status dopo la connessione deve avere `ring_overflow = 0`. Prima i sensori partivano prima di BLE e del montaggio FIT e la coda si riempiva in ~0,4 s a ogni accensione.
   - **`link_start`:** stacca la connessione da nRF Connect e riconnettiti: il primo frame raw di ogni stream ha `sequence = 0` e il bit 2 di `flags` alto; il primo frame feature il bit 4. Il validatore lo conta in `drops_by_reason.link_reconnects`, non come perdita.
   - **Stack del main:** dopo 30 s il log stampa `main stack: N bytes never used of 8192`. Se N è sotto ~1000, alza `CONFIG_ESP_MAIN_TASK_STACK_SIZE`; se è sopra ~5000, si può riportare a 4096.
   - **OTA su una band flashata via USB:** il log dice `running the factory app, nothing to confirm` (prima: `OTA init failed`). Un'immagine OTA in attesa di conferma viene confermata dopo 10 s senza perdite a partire dal ventesimo secondo; un reset prima di allora la riporta all'immagine precedente (il bootloader, non un contatore).
   - **ECG assente:** con l'AD8232 scollegato, dopo qualche secondo il bit 5 (`ecg_signal_absent`) di feature e Status va alto.
10. **Soak (6 ore, a batteria):** usa il comando eseguibile di PROCUREMENT, `uv run python scripts/bench_suite.py soak --live --manifest data/sessions/<data>/manifest.json --duration 21600 --calibration-record <serial>.transport.json`: è il bench suite a scrivere `evidence/T12_*.json`, non il solo validatore.

## 4. Cosa aspettarsi, in base a ciò che è già misurato

- **HR dal PPG:** su polso reale (BIDMC, trasmissivo, a letto) l'errore mediano è ≤ 0,5 bpm. Su un MAX30102 riflessivo al polso o al dito in movimento **non è noto**: è la riga 5.
- **RMSSD dal PPG (riga 6, soglia 5 ms):** concorda con l'ECG su 3 record BIDMC su 4 e sul quarto è ~5× più alto con ogni rilevatore provato, anche offline: la variabilità dell'intervallo del polso può differire da quella dell'ECG. **La riga 6 è INVESTIGATIONAL (MVP-2.14): il valore misurato, la soglia di 5 ms e lo stato FAIL/PASS restano nel gate report; un FAIL è investigativo e non blocca G1. `hr_accuracy` resta obbligatorio.** Non è un difetto da correggere nel firmware senza un riferimento sul banco. `CONFIG_SYNAPSE_RR_ENABLE` resta spento.
- **Margine dell'ECG:** con gain 1100× e ADC a 12 bit l'uscita satura per ingressi oltre circa +1,3 / −1,5 mV (valori nominali: range dell'ADC e mid-rail non sono misurati). Un QRS grande da torace può superarli: nel test, 0,2 % dei campioni del record 105. I battiti si trovano comunque; l'ampiezza dei picchi saturati no. Da avambraccio le ampiezze sono tipicamente minori, ma non l'ho misurato.
- **Ampiezza sbagliata, battiti giusti:** un `SYNAPSE_ECG_GAIN` sbagliato scala l'intero ECG ma non altera HR e RR. Se gli µV sembrano 2× troppo grandi o piccoli, è il gain, non il segnale.

## 5. Cosa NON è provato (non farlo credere a nessuno)

Nessun sensore, nessuna scheda, nessuna radio: tutto ciò che sta in `MVP1_8_REAL_SIGNAL.md` riguarda dati registrati altrove fatti passare nel codice C del firmware sul PC. Finché la riga 5-7 della tabella G1 non ha un numero misurato dal banco, HR, RMSSD e qualità PPG della band sono **non verificati**. Anche MVP-1.7 PR-4 (radio con la band virtuale) e la compilazione iOS restano da fare, con un dongle BLE e un Mac.
