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

## Flusso

1. Fork del repository e branch dedicato per ogni modifica.
2. Prova prima di ogni commit: test o comando eseguito con esito positivo.
3. Commit piccoli e focalizzati, uno per attività, formato Conventional.
4. Merge request su GitLab con una descrizione del problema o della funzione.
5. Nessuna push diretta sul ramo principale: tutto passa da merge request.
