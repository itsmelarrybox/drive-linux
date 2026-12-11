# Drive Linux

Backup automatico e continuo di directory locali su **Proton Drive**, per Linux, con integrazione nel desktop (system tray) e finestra di configurazione grafica.

> [!NOTE]
> **Progetto non ufficiale e in fase alfa.** Drive Linux non è affiliato a
> Proton AG né endorsed da Proton: è un progetto indipendente che usa la
> CLI ufficiale di Proton Drive. Funzionalità incompleta, API in evoluzione:
> usalo come esperimento, non come unico strumento di backup. I tuoi dati
> restano tuoi; prova su directory non critiche prima di fidarti.

## Che cosa fa

- **Backup automatico**: le directory che scegli vengono sincronizzate su Proton Drive via `proton-drive-cli`, con debounce (attende che le modifiche si assestino) e throttling (non saturi la banda).
- **Demone leggero**: un processo Python che osserva i file con inotify (watchdog) e pianifica gli upload; sopravvive ai riavvii e riprende dove ha lasciato.
- **System tray** (KDE/Plasma e ambienti compatibili StatusNotifierItem): icona con stato (idle / uploading / guasto), avvio automatico con la sessione, tooltip con l'ultimo upload riuscito.
- **Finestra di configurazione** (PySide6/Qt): elenco delle directory protette, aggiunta e rimozione.

## Perché esiste

Le directory importanti finivano caricate a mano dal browser, con copie in
sovrapposizione e nessuna continuità tra due computer. Drive Linux nasce per
essere **zero-interazione**: si configura una volta, parte con la sessione, e
da lì il backup avviene da solo. Il progetto cresce per incrementi piccoli e
verificati (Spec-Driven Development): prima il backup di una directory, poi
la configurazione grafica, poi il systray. Feedback, bug e idee sono
[benvenuti come issue](https://gitlab.com/LarryBros/drive-linux/-/issues).

## Requisiti

- Linux (testato su TUXEDO OS 24.04, Ubuntu-based)
- Python 3.12+
- [proton-drive-cli](https://proton.me/download/drive/cli) — download e installazione ufficiali; configurato e autenticato (`proton-drive-cli` nel PATH)
- Per la GUI: PySide6 (`pip install \".[qt]\"`)

### Perché PySide6 e la CLI non vengono installate automaticamente

Il pacchetto `.deb` dichiara come dipendenza automatica (apt) solo ciò che
i repository Debian/Ubuntu installano in modo affidabile (watchdog). La **CLI
di Proton Drive** non è distribuita da Debian/Ubuntu, e su alcune distribuzioni
(tra cui TUXEDO OS) la versione di PySide6 nei repository è costruita per una
versione di Qt diversa da quella del sistema: installerla via apt romperebbe
la configurazione grafica invece di crearla. Per questo sono **requisiti
documentati**, non dipendenze automatiche: l'installer e la man page ti
indicano esattamente cosa serve e da dove prenderlo. Senza la CLI il tray
esce subito con un messaggio chiaro su stderr (exit code 4) — mai una morte
silenziosa.

## Installazione

### Dal pacchetto .deb (consigliata)

Il pacchetto della release in corso è scaricabile dalla pagina
[Packages](https://gitlab.com/LarryBros/drive-linux/-/packages) del
progetto (costruito dalla pipeline CI a ogni tag `v*`):

```bash
wget https://gitlab.com/api/v4/projects/90050357/packages/generic/drivelinux/v0.1.0/drivelinux_0.1.0-1_all.deb
sudo apt-get install -y ./drivelinux_0.1.0-1_all.deb
```

apt installa watchdog dai repository; a fine installazione un messaggio ti
ricorda i due prerequisiti (CLI di Proton Drive + PySide6). Codice, voce nel
menu applicazioni, icone e man page (`man drivelinux`) vengono installati
nelle cartelle di sistema; la rimozione è pulita (`sudo apt-get remove drivelinux`).
L'avvio automatico al login non viene imposto: si attiva dal toggle
"Avvia al login" nella finestra di configurazione.

### Da sorgente (pip)

```bash
git clone https://gitlab.com/LarryBros/drive-linux.git
cd drive-linux
pip install .
```

Configurazione: `~/.config/drive-linux/config.toml`

```toml
# esempio minimale
[[directories]]
path = "/home/utente/Documents"
remote = "/drive-linux-backup/Documents"
```

Avvio del demone:

```bash
python3 -m drivelinux.daemon
```

Per la tray con avvio automatico, copia `assets/drivelinux-tray.desktop` in `~/.config/autostart/`.

## Stato e limiti

- Backup **append-only**: i file cancellati in locale restano su Drive (la gestione del "cestino remoto" è pianificata).
- Le modifiche alla configurazione richiedono il riavvio del demone.
- Non c'è ancora sync bidirezionale.

## Contribuire

Leggi [CONTRIBUTING.md](CONTRIBUTING.md) e [CODING.md](CODING.md): convenzioni di commit (Conventional Commits) e stile del codice. Contributi via merge request su GitLab. Il nome del progetto è provvisorio: proposte benvenute anche per quello.

## Licenza

[MIT](LICENSE)

## Pipeline CI

Il repository definisce una pipeline GitLab (`.gitlab-ci.yml`) attivata
**esclusivamente dai tag `v*` protetti**: i push su branch non innescano
nulla. Sequenza:

1. **test** — suite completa (pytest) in un virtualenv isolato, parti Qt in
   modalità offscreen (`QT_QPA_PLATFORM=offscreen`);
2. **build** — pacchetto `.deb` costruito da `scripts/build-deb.sh`
   (unica fonte della logica di build), con verifica del nome artefatto
   atteso `dist/drivelinux_<versione>-1_all.deb`;
3. **publish** — caricamento del `.deb` su **GitLab Generic Packages**
   (autenticazione via `CI_JOB_TOKEN`, nessun segreto custodito nel
   progetto). L'artefatto si scarica da *Deploy → Packages*.

Per battere una release: creare e spingere un tag `v*` (es. `v0.1.0`);
la pipeline porta il pacchetto fino alla pagina Packages del progetto.
