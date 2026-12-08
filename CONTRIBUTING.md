# CONTRIBUTING.md

## Setup

```bash
pip install --user -e .          # pacchetto + dipendenze runtime
pip install --user pytest        # per i test
python -m drivelinux.daemon --help
pytest                           # suite di test
```

Su Python gestito da distro (PEP 668) serve `--break-system-packages`.

## Conventional Commits

Formato: `<tipo>(<scope>): <descrizione>`, righe successive per dettagli e prove.

Tipi usati: `feat`, `fix`, `docs`, `test`, `chore`, `refactor`. Scope consigliato: componente (`config`, `invoker`, `watcher`, `scheduler`, `cli`, `daemon`).

Esempi:

```
feat(config): config loader + normalizzatore (task 1.3)
test(invoker): stub CLI per tutte le strategie
```

Ogni commit referenzia il task OpenSpec di `openspec/changes/us1-core-backup/tasks.md` quando applicabile.

## Flusso

1. Modifiche solo per task dichiarati nella sessione di delivery corrente.
2. Prova prima del commit: comando/test eseguito con esito positivo.
3. Commit dopo ogni task completo, non cumulativi su più task.
4. Nessun push previsto: repo locale su host1, snapshot su `~/Workspace/Archivio/` a chiusura.
