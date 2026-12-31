# Dal nulla alla prima misura reale (guida per chi parte senza hardware)

Vale per il **Kit 2.0** (ESP32-S3, MAX30001 o MAX30003, MAX30101, ICM-42688-P, INA219; immagine `band-kit2`). Complementa, non sostituisce, `PROCUREMENT.md` (cosa comprare) e `BRINGUP_SOP.md` (cablaggio, flash, misure): qui c'è ciò che quei due documenti presuppongono, nell'ordine in cui serve. Per il vecchio kit AD8232: `SMOKE_KIT_V1.md`.

## 0. Sicurezza (leggi prima di appoggiare un elettrodo)

Regole complete in `BRINGUP_SOP.md`, sezione *Safety*. In breve: **elettrodi sul corpo solo con la band a batteria LiPo e USB scollegato**; flash, configurazione e log si fanno *prima* di indossarla; durante l'uso sul corpo il monitoraggio avviene solo via BLE (o da un portatile a batteria, non in carica); qualsiasi strumento a rete si collega agli ingressi **solo fuori dal corpo**; LiPo caricata fuori dal corpo e mai incustodita, mai una cella gonfia o ammaccata; elettrodi monouso su pelle integra, tolti al primo arrossamento. La rig è un prototipo di ricerca, non un dispositivo medico, e non ha isolamento galvanico.

## 1. Cosa manca rispetto a PROCUREMENT.md

PROCUREMENT non ha righe d'acquisto per gli strumenti (multimetro, power meter, generatore): è debito dichiarato in MVP-2.21. Senza strumenti:

| Serve per | Cosa | Costo indicativo | Bloccante? |
|---|---|---|---|
| Righe 1-2 (corrente a riposo e in streaming) | **USB power meter** in linea (al posto dell'alimentatore da banco). L'INA219 del kit misura già la corrente durante la registrazione | ~10 € | No: c'è già l'INA219 |
| Cablaggio e INA219 (carico noto, §0 e §4a della SOP) | **Multimetro** con scala mA | 15-25 € | Sì, per verificare l'INA219 e i collegamenti |
| Frequenza cardiaca di riferimento | **Fascia toracica BLE** con la sua app o un orologio (il telefono con Averyn è già impegnato con la band) | nel kit | Sì |
| Rumore ECG (§4a.1) | Nulla: ingressi in corto con un filo | 0 € | No |
| Collegare la scheda PPG (e spesso le altre) | **Saldatore, stagno, pin header 2,54 mm**: la SEN-16474 arriva con i fori vuoti e il pin INT non è sul connettore Qwiic. Salda prima del giorno 1 | da comprare, se manca (PROCUREMENT, riga 12) | Sì |
| Oscilloscopio | Nessuna riga della tabella G1 lo richiede | n.d. | No |
| Telefono | L'**iPhone** che hai: app **nRF Connect** per vedere i servizi BLE e **Averyn** per la registrazione del punto 7 (§2b). Se il Bluetooth dell'iPhone dà problemi, un Android 13+ (PROCUREMENT, riga 11) | 0 € | Solo per nRF Connect e Averyn: il banco sul PC va avanti senza |
| PC | Radio BLE in ruolo *central*. Il blocco incontrato in MVP-1.7 riguarda solo il ruolo *periferico*; il PC come *central* con `bleak` non è stato provato con questo client | già ce l'hai | Da verificare (§2) |

Note sulla lista di PROCUREMENT:
- **ECG:** il 2026-12-25 il MAX30001 era ordinabile con spedizione in 12–15 giorni, il MAX30003 in 7–10. Se il primo è di nuovo esaurito quando ordini, prendi il **MAX30003**: stesso canale ECG, stessa immagine, manca solo la bio-impedenza.
- **IMU:** compra un breakout che dichiari TDK InvenSense. In giro ci sono cloni con altri registri: il driver accetta solo WHO_AM_I `0x47`. Il pin **CS** deve essere accessibile, perché va a 3V3.
- **PPG:** prendi la **SparkFun SEN-16474**. Il LED verde vuole 4,5-5,5 V e il kit ha solo 3,3 V: quella scheda li genera da sé, una generica può lasciarlo spento. Deve comunque essere un MAX301**01**. Un MAX30102 ha la stessa identità e il firmware non può distinguerlo: il suo canale "verde" sarebbe luce ambiente.
- ESP32-S3 **N8R8** (WROOM-1), **non** N16R8V.
- **Regolatore buck-boost 3,3 V**: senza, la band non può stare a batteria in modo corretto (4,2 V sul pin 3V3 sono fuori specifica).

## 2. Da fare adesso, senza hardware

1. **Toolchain.** Su questa macchina ESP-IDF v5.5.5 è già installato in `~/esp/esp-idf`. `export.ps1` usa il Python di default della shell: con il 3.14 di sistema fallisce ("python_env idf5.5_py3.14_env not found"), l'ambiente installato è `idf5.5_py3.12_env`. In PowerShell, in ogni nuova shell: `$py="$env:APPDATA\uv\python\cpython-3.12-windows-x86_64-none"; $env:PATH="$py;$py\Scripts;$env:PATH"; . "$env:USERPROFILE\esp\esp-idf\export.ps1"`, poi `uv run python tools/check_toolchain.py` (verificato il 2026-11-12: READY).
2. **`sdkconfig` vecchio (trappola).** ESP-IDF tiene i valori già presenti e non applica i nuovi default: prima di ogni compilazione dopo un `git pull` o un cambio di variante cancella `firmware/esp32_band/sdkconfig` (`BRINGUP_SOP.md` §1). Vale per la variante, la PSRAM, l'MTU preferito e i blocchi mbuf di NimBLE. Compila con pochi job (`ninja -j2`) se la RAM libera è sotto 2 GB.
3. **Radio del PC (verificata 2026-11-12).** Una scansione di sola lettura: `uv run python -c "import asyncio, bleak; print(asyncio.run(bleak.BleakScanner.discover(5)))"`. Ha elencato un dispositivo BLE vicino: il PC fa da *central*. Non prova ancora la connessione e le notifiche GATT con la band (serve la scheda o un dongle per la band virtuale).
4. **Il gate senza hardware** (già verde, da rieseguire dopo ogni modifica): `uv run python scripts/validate_phase1_entry.py --config config/hardware_bringup.yaml --dry-run` e `uv run pytest tests/test_sop_end_to_end.py tests/test_averyn_report.py`. Il SOP completo viene eseguito qui su dati sintetici: se non gira qui, non girerà sul banco.

## 2b. Prepara Averyn prima del pacco

Serve il telefono, non la band. Si prova tutto con la **sola fascia toracica**: se qualcosa non va, non è colpa della band. Questi passi sono stati letti nel codice e nei documenti di Averyn, non eseguiti: **Averyn non è mai girata su un iPhone**.

1. **App per iPhone**, da `main` di Averyn a `4e29f54` o successivo (ADR-0046). Nel repository Averyn: `gh workflow run ios.yml`, a fine corsa `gh run download --name Averyn-ipa`, poi firma e installa l'`.ipa` da Windows con il tuo Apple ID (uno strumento di sideloading, per esempio Sideloadly: la documentazione di Averyn non ne nomina uno). Con un Apple ID gratuito l'app smette di aprirsi dopo 7 giorni e va reinstallata. **Server e account non servono** per registrare ed esportare.
2. **Sensore:** nella scheda *Sensori* scegli la fascia. Averyn si collega solo al sensore scelto lì: quando passi alla band, cambialo.
3. **Consensi:** in *Sensori › Dati sanitari dai sensori* consenti "Qualità del segnale" e "Segnali grezzi della band" **prima** di registrare. Senza il secondo la registrazione riesce ma non contiene nessun segnale grezzo.
4. **Registrazione di 10 minuti, "Al chiuso"**, con la fascia e **a schermo bloccato**: parte subito, senza GPS. Controlla che alla fine durata e battito coprano tutti i 10 minuti: che iOS tenga viva l'app senza posizione non è provato.
5. **Esportazione:** *Impostazioni › Esporta tutto (ZIP)*, poi porta lo ZIP su questo PC. Con la sola fascia `averyn_report.py` risponde che non c'è nessuna registrazione grezza della band: a questo punto è giusto così.
6. **Con un Android** i passi sono gli stessi (in Averyn: *Impostazioni › Sensori* e *Impostazioni › Dati sanitari dai sensori*). **Sito e copia sul server** sono facoltativi: `docs/deployment/self-hosting.md` di Averyn.

## 2c. Tempo 0: la sola scheda, prima dei sensori

Serve solo la ESP32-S3 DevKitC-1 N8R8 con il cavo USB. L'immagine **`band-sim`** è il firmware del Kit 2.0 con un segnale finto a risposta nota: **75 bpm** su ECG, infrarosso, rosso e verde, IMU ferma. Radio, buffer, shell USB e strumenti del PC sono quelli veri. Nessun elettrodo e nessuna persona: manifest `bench`, e l'USB può restare collegato.

**Non è mai una prova per G1.** La scheda è la stessa del kit vero, quindi il seriale è lo stesso: per questo ogni prova dal vivo con `band-sim` finisce in `FAIL`, con il gate `sensors_are_real`. Conta *quali* righe sono rosse.

| Rossi attesi | Perché |
|---|---|
| `sensors_are_real` | i campioni sono simulati |
| `power_telemetry_measured`, `measured_power_in_kit_envelope` | non c'è l'INA219, e non si simula una potenza |
| Test di fabbrica: `i2c_ppg`, `i2c_imu`, `i2c_power_monitor`, `selftest_power_monitor`, e quindi `FACTORY RESULT` | sul bus non c'è nessuno |

**Ogni altro rosso è un difetto vero: fermati lì.** In PowerShell, prima di cominciare: `$env:SYNAPSE_BUILD_VARIANT = "band-sim"`. Usa sempre un `--gate-report` tuo, come qui sotto: un soak simulato nel report predefinito resterebbe protetto e impedirebbe di salvare quello vero.

1. **Flash.** `uv run python scripts/build_and_flash_firmware.py --variant band-sim --port COM3 --clean --monitor`. Nel log: `[band-sim]`, la riga `SIMULATED sensors`, `stream_ecg`, `stream_ppg` e `stream_imu` in `PASS`, nessun riavvio.
2. **Memoria.** Dopo 30 s annota `main stack` e `internal heap`: sono i primi numeri veri. Sotto circa 1000 byte lo stack va alzato.
3. **nRF Connect e associazione.** Senza associarti, il battito `0x2A37` si legge; iscrivendoti a un segnale grezzo il telefono deve chiedere l'associazione (su iPhone la richiesta è del sistema), e nel log compare `Link encrypted`. Spegni e riaccendi la scheda: la riconnessione non la richiede più. Poi tieni premuto **BOOT** 5 secondi a band accesa: `every paired phone forgotten: restarting`; dimentica la band anche nel telefono. Servizio `A1B2C3D4-E5F6-4A7B-8C9D-0E1F2A3B4C70` con otto caratteristiche; versione hardware `band-sim`. Stacca, riconnetti e iscriviti di nuovo (le iscrizioni non restano): il primo frame ha `sequence = 0` e il bit 2 di `flags`.
4. **Calibrazione e rilettura.** I comandi del punto 5 di §3, poi `uv run python scripts/bench_suite.py config-readback --serial <serial> --address <indirizzo-ble>`. La riga T04b è `FAIL` per costruzione; nel file in `evidence/` devono esserci `succeeded_on_attempt`, `variant_match: true` e `missing_keys` vuoto: il JSON lungo è arrivato intero.
5. **PC.** Alla prima connessione il PC si associa da solo (accetta l'eventuale notifica di Windows). 60 secondi, poi 30 minuti:

   `uv run python scripts/bench_suite.py stream --live --manifest <bench.json> --calibration-record <serial>.transport.json --gate-report data/live_validation/sim_stream.json`

   `uv run python scripts/bench_suite.py drops-window --live --manifest <bench.json> --calibration-record <serial>.transport.json --gate-report data/live_validation/sim_drops.json`

   Solo i rossi attesi, `dropped_frames` a zero.
6. **Averyn, 10 minuti, in casa.** Scegli la band nella scheda *Sensori*, controlla i consensi (§2b, passo 3) e registra "Al chiuso", a schermo bloccato: non serve il GPS. Chiudi prima gli strumenti del PC: la band accetta una connessione sola. Poi esporta lo zip (§2b, passo 5) e `uv run python scripts/averyn_report.py <zip> --out data/sessions/averyn`. Atteso: **75 ± 1 bpm** in ogni colonna e zero frame persi.
7. **Venti connessioni (MTU).** Con il monitor USB aperto, avvia e ferma venti registrazioni "Al chiuso" in Averyn, senza aprire la pagina *Sensori* (si collega anche lei). Nel log della band deve esserci **una** riga `Connected handle=` per avvio. Di più significa che la connessione cade e riparte: il sospetto è la richiesta dell'MTU fatta da entrambi (`ble_gattc_exchange_mtu` in `ble_gatt_server.c`). Annota modello del telefono e versione del sistema.
8. **Lontano e ritorno.** Durante una registrazione allontanati finché cade, poi torna. La perdita deve essere contata nel report, il tempo deve continuare, Averyn deve ricollegarsi da solo.
9. **Sei ore**, in un altro giorno:

   `uv run python scripts/bench_suite.py soak --live --manifest <bench.json> --duration 21600 --calibration-record <serial>.transport.json --gate-report data/live_validation/sim_soak.json`

   Zero perdite, e l'orologio a 32 bit della band fa il giro cinque volte (ogni 71,6 minuti).

**Quando arrivano i sensori:** `Remove-Item Env:SYNAPSE_BUILD_VARIANT`, flash di `band-kit2`, calibrazione da capo.

## 3. Il giorno in cui arriva il pacco

**Se manca ancora la scheda ECG, non aspettare: tempo A.** Con scheda, PPG, IMU e INA219 si prova tutto il resto. Fai i punti 1-5; poi, a batteria e con l'USB scollegato, il carico noto (T09), 60 secondi e 30 minuti di stream, e 10 minuti con Averyn (punto 7) con un dito fermo sul PPG e la fascia toracica: il report confronta la luce infrarossa e la verde con la fascia. In questo tempo `init_ecg`, `selftest_ecg`, `stream_ecg`, `FACTORY RESULT` e la frequenza ECG sono **rossi, ed è atteso**: prova radio, PC, telefono e Averyn, non chiude T05, T11 o T13. Conta che non ci siano perdite negli altri stream e nessun altro rosso.

**Tempo B, con l'ECG montato:** ricomincia dal punto 1. Segui `BRINGUP_SOP.md` nell'ordine e **fermati al primo punto rosso**. I dettagli in più:

1. **§0 Cablaggio**, dal foglio `WIRING_KIT2.md`. Col multimetro, prima di dare corrente: nessun corto tra 3V3 e GND; SPI dell'ECG su 12/11/13/14 (SCLK/MOSI/MISO/CS); I²C su SDA 8 e SCL 9; INT PPG 5 e INT IMU 6; **AD0 dell'IMU a massa** (0x68) e **CS dell'IMU a 3V3** (basso = SPI: a 0x68 non risponde nessuno). Non usare GPIO 26-37 (flash SPI e PSRAM ottale). Con SDA a riposo il bus deve leggere ~3,3 V: ~1,8 V significa che un breakout tira le pull-up al suo 1,8 V. Cavo sulla porta **UART** della DevKit.
2. **§1 Flash.** `uv run python scripts/build_and_flash_firmware.py --variant band-kit2 --port COM3 --clean --monitor`. Nel log deve comparire `[band-kit2]`. Appena il monitor si apre premi **Ctrl+T, poi Ctrl+L**: da lì il log finisce anche in un file `log.<nome>.<data>.txt` in `firmware/esp32_band/`. Premi EN sulla scheda per registrare un avvio completo, esci con Ctrl+] e passa subito il file a T03 (`bench_suite.py sensors --log <file>`): dopo cinque minuti non vale più.
3. **§1a Test di fabbrica**, con la band ferma sul tavolo e senza elettrodi: parte da solo, dura circa 13 s e deve finire con `FACTORY RESULT: PASS`, comprese le righe `selftest_ecg`, `selftest_ppg` e `selftest_imu`. Guarda anche la scheda PPG: **il LED verde deve essere acceso**. La riga `selftest_power_monitor` dice `battery not connected`: via USB, con la batteria scollegata, è giusto così. I valori d'esempio nella SOP sono illustrativi.
4. **§2 nRF Connect.** Il servizio `A1B2C3D4-E5F6-4A7B-8C9D-0E1F2A3B4C70` con otto caratteristiche. `MAG` resta muta: questo kit non ha il magnetometro.
5. **§0b Calibrazione via USB.** Il seriale è `SYN-` + 12 cifre del MAC: `--dump` deve mostrare lo stesso valore del log `SYNAPSE_ID`.

   `uv run python scripts/factory_calibrate.py --port COM3 --led 1F,1F --battery 2000 --instrument DMM-17 --fw 1.0.0 --operator "<nome>" --uncertainty 1 --reboot`

   `--battery` è la capacità della cella **montata** (nel kit ci sono 500 e 2000 mAh): se la cambi, ripeti il comando. Poi esporta il record, che ogni prova dal punto 6 in avanti richiede:

   `uv run python scripts/factory_calibrate.py --serial <serial> --export data/calibration/<serial>.transport.json`

   Il primo giorno configura **solo via USB**. Non associare la band dalle impostazioni Bluetooth di Windows: i tool del PC si associano da soli alla prima connessione, e le chiavi restano da tutte e due le parti anche dopo uno spegnimento (mai provato su radio). Se la band le ha perse (BOOT tenuto premuto, flash con cancellazione), rimuovila anche dal PC e dal telefono.

   Non c'è un gain da misurare. `--uncertainty` resta obbligatorio: è quella del multimetro. Il bias IMU si calcola con `scripts/calibrate_imu.py` su 10 s di band ferma e si passa con `--imu-json`.
6. **§4a, fuori dal corpo ma a batteria, con l'USB scollegato** (con l'USB la corrente non passa dall'INA219 e la prova fallisce). Rumore con ECGP ed ECGN in corto (T14, ≤ 30 µV) e INA219 con un carico noto (T09). Poi `bench_suite.py stream` per 60 s (T05) e `drops-window` per 30 minuti (T13), senza perdite. Con un manifest `bench` i gate di HR sono N/A e la qualità PPG è solo riportata, perché sul tavolo non c'è polso: è atteso.
7. **§3, sul corpo, a batteria e con l'USB scollegato.** Manifest con pseudonimo `S001` e consenso; senza `--manifest` il registratore non parte. In quest'ordine:
   - elettrodi sui **due polsi**, 5 minuti seduto e fermo con la fascia toracica, con `bench_suite.py heart-rate` (T06 e T07, comando in `BRINGUP_SOP.md` §3): alla fine il comando chiede la media della fascia **negli stessi minuti**, scarto ≤ 2 bpm;
   - ancora sui due polsi, 10 minuti **seduto**, registrati con **Averyn** con il tipo "Al chiuso" (§2b, passo 4), poi export (dal sito o dall'app) e `uv run python scripts/averyn_report.py export.zip --out data/sessions/averyn` (§3c): HR da ECG, infrarosso e verde fianco a fianco;
   - elettrodi sull'**avambraccio**, 5 minuti, e `uv run python scripts/g1_measure.py ecg <capture.xdf>`: è una misura, non un esame. Non trovare battiti qui è un risultato, non un guasto.
8. **Riferimenti umani.** La media della fascia si scrive quando il comando la chiede; il riferimento RMSSD va in `--session-overrides`, mai in un file tracciato. La firma viene da `--verified-by` in riga di comando. Le correnti misurate a mano (righe 1 e 2 di PROCUREMENT) vanno in `--bench-values`. `gate_report.json` non si scrive mai a mano; `--gate-report <percorso>` tiene un report per ogni tentativo.
9. **Cosa leggere nel log (mai provato su una scheda: può smentirci).**
   - **ECG:** `INFO reads ...` = SPI o alimentazione; `the PLL does not lock` = manca il clock a 32,768 kHz; `FIFO reset` ripetuto = letture in ritardo o un filo dati bloccato.
   - **Un sensore che smette di rispondere:** `<sensore>: 50 reads in a row failed ...` una volta sola, e `<sensore> answers again` quando torna. Scollegare SDA per 2 secondi e ricollegarlo è il modo più rapido per vederlo.
   - **Bus I²C dopo un timeout:** `transfer timed out: I2C bus reset ...`. Se il bus resta morto, togli corrente al sensore.
   - **IMU dopo un warm reset:** premi EN più volte di fila; deve ripartire sempre.
   - **Batteria:** al banco deve essere "non disponibile", non una percentuale.
   - **Shell di calibrazione:** dopo `SYNAPSE calibration shell ready` scrivi `help`: deve rispondere.
   - **Nessuna perdita al boot:** il primo Status dopo la connessione ha `ring_overflow = 0`.
   - **`link_start`:** stacca e riconnetti da nRF Connect: il primo frame di ogni stream ha `sequence = 0` e il bit 2 di `flags` alto.
   - **Stack del main:** dopo 30 s, `main stack: N bytes never used of 8192`. Sotto ~1000 va alzato. Subito sotto, `internal heap: N bytes free at the lowest point`: annotalo, i buffer radio di MVP-3.4 occupano circa 24 kB in più.
   - **Watchdog:** al banco segnala soltanto (`Task watchdog got triggered`), dopo 30 s.
10. **Soak (6 ore, a batteria),** in un altro giorno: `uv run python scripts/bench_suite.py soak --live --manifest data/sessions/<data>/manifest.json --duration 21600 --calibration-record <serial>.transport.json`. Si fa con la cella da 2000 mAh, addosso o sul tavolo: il soak giudica integrità, durata, potenza e configurazione, non il battito. Alla fine il PC controlla il file per qualche minuto: non chiudere la finestra.
11. **Verdetto:** `uv run python scripts/g1_acceptance.py`.

**Il primo giorno la band la usi solo tu, in un posto controllato:** il link è cifrato con chiavi conservate (contratto 2.6), ma l'associazione non è mai stata provata su radio ed è "Just Works" (PDR-02: non prova chi si sta associando). Prima di darla ad altri vanno passati i punti 3-6 di §2c (PDR-10 in `docs/product/DECISIONS.md`).

## 4. Cosa aspettarsi, in base a ciò che è già misurato

- **HR dal PPG:** su polso reale (BIDMC, trasmissivo, a letto) l'errore mediano è ≤ 0,5 bpm. Su un MAX30101 riflessivo al polso, fermo o in movimento, **non è noto**: è la riga 5.
- **RMSSD dal PPG (riga 6, soglia 5 ms):** concorda con l'ECG su 3 record BIDMC su 4 e sul quarto è ~5× più alto con ogni rilevatore provato, anche offline: la variabilità dell'intervallo del polso può differire da quella dell'ECG. **La riga 6 è INVESTIGATIONAL (MVP-2.14): il valore misurato, la soglia di 5 ms e lo stato FAIL/PASS restano nel gate report; un FAIL è investigativo e non blocca G1. `hr_accuracy` resta obbligatorio.** Non è un difetto da correggere nel firmware senza un riferimento sul banco. `CONFIG_SYNAPSE_RR_ENABLE` resta spento.
- **PPG, tempi:** l'oscillatore del sensore non è quello della band. In simulazione, con uno scarto dello 0,5-1 %, restano 6-8 ms di RMSSD fittizia (erano 13-18 prima di MVP-3.1). Lo scarto del chip vero non è noto: si ricava dal conteggio dei campioni su 30 minuti.
- **Ampiezza dell'ECG:** ai due polsi il segnale è quello di una derivazione I. Sull'avambraccio sarà molto più piccolo; quanto, lo dirà `g1_measure.py ecg`.

## 5. Cosa NON è provato (non farlo credere a nessuno)

Nessun sensore, nessuna scheda, nessuna radio: tutto ciò che sta in `MVP1_8_REAL_SIGNAL.md` riguarda dati registrati altrove fatti passare nel codice C del firmware sul PC. Finché la riga 5-7 della tabella G1 non ha un numero misurato dal banco, HR, RMSSD e qualità PPG della band sono **non verificati**. Anche MVP-1.7 PR-4 (radio con la band virtuale) e la compilazione iOS restano da fare, con un dongle BLE e un Mac.
