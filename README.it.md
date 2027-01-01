# jefit2garmin su NAS, con Docker

Copia le serie registrate in Jefit (esercizi, ripetizioni, pesi) **dentro** l'attività "Forza"
registrata dall'orologio Garmin. L'attività resta una sola, con la sua frequenza cardiaca: viene
sostituito solo l'elenco delle serie.

Questo è un fork di [john5788/jefit2garmin](https://github.com/john5788/jefit2garmin), con la
stessa licenza (AGPL-3.0-or-later). Il [README originale](README.md), in inglese, spiega il
programma nel dettaglio. Differenze principali:

- gira in Docker a intervalli regolari, configurato da un file `.env`;
- aspetta 120 minuti (modificabili) dalla fine dell'allenamento prima di sincronizzarlo;
- non crea mai attività nuove: se manca quella dell'orologio, aspetta e lo scrive nel log;
- il servizio usa solo i token Garmin salvati: la password Garmin non è scritta da nessuna parte;
- se Jefit cambia formato si ferma con un errore, invece di dire "nessun allenamento";
- un bot Telegram facoltativo chiede come abbinare gli esercizi nuovi e avvisa dei guasti;
- il dry-run mostra l'attività di destinazione, gli esercizi, le ripetizioni e i pesi.

Jefit e Garmin non offrono API ufficiali per questo uso: un loro cambiamento può interrompere il
servizio in qualsiasi momento.

Tutti i comandi qui sotto si danno nella cartella del progetto, sul NAS.

## Avvio

Servono Docker con Compose e un account Jefit con username (o email) e password. Chi entra in Jefit
con Google o Apple deve prima impostare una password da <https://www.jefit.com/login/forgot-password>
e controllare che, entrando con quella, si vedano gli stessi allenamenti.

1. **Scarica il progetto**, in una cartella leggibile solo da te:

   ```bash
   git clone -b nas-docker https://github.com/KikoWTI360/jefit2garmin.git
   ```
   ```bash
   cd jefit2garmin && mkdir -p userdata && chmod 700 . userdata
   ```

2. **Crea il file `.env`** e scrivici `PUID` e `PGID`, cioè i numeri dati da `id -u` e `id -g`:

   ```bash
   cp .env.example .env && chmod 600 .env
   ```

3. **Salva il login Jefit** nel `.env` (la password non si vede mentre la scrivi):

   ```bash
   sh docker/jefit-login.sh
   ```

4. **Costruisci l'immagine:**

   ```bash
   docker compose build cli
   ```

5. **Fai il login Garmin**, con l'eventuale codice 2FA. Vengono salvati solo i token:

   ```bash
   docker compose run --rm cli --garmin-login
   ```

6. **Guarda cosa farebbe**, senza scrivere nulla su Garmin:

   ```bash
   docker compose run --rm cli --latest --dry-run
   ```

7. **Sincronizza solo l'ultimo allenamento** e controlla il risultato su Garmin Connect:

   ```bash
   docker compose run --rm cli --latest
   ```

8. **Attiva il servizio.** Prima decidi da quale giorno partire: a ogni giro guarda gli ultimi 28
   giorni e **sostituisce le serie** delle attività che corrispondono a un allenamento Jefit. Per
   escludere quelli vecchi scrivi una data in `SYNC_NOT_BEFORE`. Poi togli il `#` davanti a
   `COMPOSE_PROFILES=scheduler` nel `.env` e avvia:

   ```bash
   docker compose up -d
   ```

Per fermarlo: `docker stop jefit2garmin`. Per riavviarlo: `docker start jefit2garmin`.

## Impostazioni (`.env`)

| Variabile | Predefinito | Significato |
|---|---|---|
| `JEFIT_USERNAME`, `JEFIT_PASSWORD` | | login Jefit, tra apici singoli; la password non può contenere un apostrofo |
| `PUID`, `PGID` | | proprietario dei file in `userdata/` |
| `TIME_ZONE` | `Europe/Rome` | decide il giorno dell'allenamento e gli orari mostrati |
| `SYNC_DELAY_MINUTES` | `120` | minuti di attesa dalla fine dell'allenamento |
| `SYNC_INTERVAL_MINUTES` | `120` | minuti tra un giro e l'altro |
| `SYNC_WINDOW_DAYS` | `28` | quanti giorni indietro guardare |
| `SYNC_NOT_BEFORE` | vuoto | mai toccare allenamenti prima di questo giorno (`AAAA-MM-GG`) |
| `TELEGRAM_BOT_TOKEN` | vuoto | codice del [bot Telegram](#bot-telegram); è un segreto |
| `COMPOSE_PROFILES` | spento | `scheduler` attiva il servizio |

Dopo ogni modifica al `.env` ridai `docker compose up -d`.

## Comandi utili

Vanno tutti dopo `docker compose run --rm cli`:

| Opzione | Effetto |
|---|---|
| `--dry-run` | mostra cosa farebbe; si può unire a tutte le opzioni di data |
| `--latest` | solo l'ultimo allenamento |
| `--date 2027-01-15` | solo quel giorno |
| `--since 2027-01-01` | da quel giorno in poi (ignora `SYNC_NOT_BEFORE`) |
| `--no-wait` | non aspetta `SYNC_DELAY_MINUTES` |
| `--overwrite-garmin-edits` | sostituisce anche le serie che hai corretto a mano su Garmin Connect |

Senza quest'ultima opzione, le serie modificate a mano dopo un sync non vengono toccate.

## Esercizi

L'abbinamento tra esercizi Jefit e Garmin sta in `userdata/exercise_map.toml`, modificabile con un
editor di testo. Un esercizio mai visto viene aggiunto in fondo, sotto `[unreviewed]`:

- se il nome coincide con uno Garmin, è già abbinato;
- altrimenti `category` è vuoto: **le sue serie non vengono inviate** e ogni giro lo segnala, finché
  non lo compili.

I valori validi sono elencati in `userdata/state/garmin_exercises.md`. Con `name = ""` si usa la
voce generica della categoria.

Un abbinamento aggiunto o cambiato dopo vale anche per gli allenamenti già caricati, se sono tra
quelli che il servizio guarda ancora (`SYNC_WINDOW_DAYS`, `SYNC_NOT_BEFORE`).

## Bot Telegram

Facoltativo. Ti scrive quando un esercizio Jefit non ha un corrispondente su Garmin: tocchi uno dei
nomi proposti, oppure scrivi parte del nome in inglese e scegli tra i risultati. L'allenamento si
aggiorna subito dopo. Ti avvisa anche se il login scade o se la sincronizzazione fallisce tre volte
di seguito.

1. In Telegram apri [@BotFather](https://t.me/BotFather), manda `/newbot` e scegli nome e username.
   Ti dà un codice (*token*): è una password, non condividerlo.
2. Sul NAS, in un terminale:

   ```bash
   sh docker/telegram-login.sh
   ```

   Incolla il codice, poi apri sul telefono il link che compare e premi **Avvia**.

Il bot risponde solo alla chat collegata con quel link. Per cambiare un abbinamento scrivigli
`/cambia` e parte del nome Jefit, ad esempio `/cambia fly`. I nomi degli esercizi e il testo degli
errori passano dai server di Telegram; login e token no. Il bot non apre porte sul NAS. Per
spegnerlo svuota `TELEGRAM_BOT_TOKEN` e ridai `docker compose up -d`.

## Rifare il login Garmin

Quando i token scadono il log dice:

```
error: login: the saved Garmin login is missing, expired or refused (...)
```

Il servizio non ritenta mai con la password. Rifai il login:

```bash
docker compose run --rm cli --garmin-login
```

Il giro successivo riparte da solo e recupera gli allenamenti rimasti indietro. Se il login fallisce
**non insistere**: troppi tentativi possono bloccare l'account. Leggi prima il motivo nel log.

## Aggiornare

Il contenuto di `.env` e `userdata/` resta com'è.

```bash
git pull --ff-only
```
```bash
docker compose build cli
```
```bash
docker compose up -d
```

Se sul NAS non c'è `git`, si può usare da un container:

```bash
docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/git" alpine/git pull --ff-only
```

Dopo un aggiornamento prova un `--dry-run` prima di lasciar lavorare il servizio.

## Quando smette di funzionare

Il container risulta **unhealthy** se l'ultimo giro è fallito. Guarda i log:

```bash
docker logs --tail 50 -t jefit2garmin
```
```bash
tail -n 50 userdata/logs/jefit2garmin.log
```

Il secondo è più dettagliato e comprende anche i comandi dati a mano.

| Nel log | Cosa vuol dire | Cosa fare |
|---|---|---|
| `waiting until ... to sync it` | non sono ancora passati i minuti di attesa | nulla |
| `no strength activity from the watch overlaps` | manca l'attività Forza dell'orologio a quell'ora | sincronizza l'orologio; controlla che l'attività sia di tipo Forza |
| `the saved Garmin login is missing, expired or refused` | token Garmin non più validi | [rifai il login](#rifare-il-login-garmin) |
| `rate limited by Garmin` | troppe richieste | aspetta; riprova da solo al giro dopo |
| `auth/login: HTTP 4xx (check username and password)` | login Jefit rifiutato | `sh docker/jefit-login.sh`, poi `docker compose up -d` |
| `JEFIT FORMAT CHANGED` | Jefit ha cambiato il sito | va aggiornato `src/jefit2garmin/clients/jefit.py`: cerca un aggiornamento del progetto originale |
| `Jefit's calendar has a workout on this day, but Jefit returned none` | risposta di Jefit incoerente | se si ripete, come sopra |
| `is not mapped; its sets were left out` | esercizio senza abbinamento | rispondi al bot Telegram o compila [`exercise_map.toml`](#esercizi) |
| `has invalid Garmin exercises` | riga sbagliata in `exercise_map.toml` | correggi la riga indicata |
| `Garmin rejected the sets` | Garmin non accetta un abbinamento | i dettagli sono in `userdata/state/failed/` |
| `were edited in Garmin Connect; not overwriting` | hai corretto le serie a mano | nulla, o `--overwrite-garmin-edits` |
| `No Jefit workouts in the selected days` | nessun allenamento nel periodo | se ne hai fatti, controlla di usare lo stesso account Jefit nell'app |
| `permission denied ... docker.sock` | il tuo utente non può usare Docker | su Synology può succedere dopo un riavvio o un aggiornamento: ripristina il gruppo del socket |

Gli errori di rete si risolvono di solito da soli al giro successivo.

## Dati e backup

In `userdata/` ci sono i token Garmin, lo stato del sync, la mappa degli esercizi e i log. Con il
`.env` è tutto ciò che serve salvare. **Sono dati riservati**: i token danno accesso al tuo account
Garmin. Né `userdata/` né `.env` finiscono in git o nell'immagine Docker.

Prima di sostituire le serie di un'attività, il programma salva quelle originali in
`userdata/state/sync_state.db`. Non c'è però un comando per ripristinarle, e `--reset` cancella anche
quella copia insieme ai token.

Il container usa la rete del NAS (`network_mode: host`), perché su alcuni Synology il DNS non
funziona sulla rete interna di Docker. Fa solo connessioni in uscita e non apre porte.
