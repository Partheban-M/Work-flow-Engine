# INIHOME Customer app

One desktop app, Electron + React + TypeScript: onboarding, to-do home, roadmap, task
details, money and progress, preferences, family, voice input.

> **This branch contains the Customer app only.** The Partner app (vendor, architect,
> labour, quality checker, coordinator) is not part of this branch. It is maintained
> separately by Cyril on `mobile-application-frontend`.

The app runs in one of two modes:

| Mode | When | Where the journey lives |
|---|---|---|
| **Integrated** | `INIHOME_BACKEND_URL` is set | in the Python workflow service. Only the service changes task state |
| **Demo** | `INIHOME_BACKEND_URL` is not set | in `data/workflow_data.json`, changed by the TypeScript engine in `src/shared/engine` |

What is connected, what is not, and the test results: `../docs/integration/INTEGRATION_STATUS.md`.
Technical detail of the connection: `INTEGRATION.md`.

There is no login. The app asks only for a name.

## Run it

You need Node.js. In this folder:

```bash
npm install
```

Integrated mode needs the service running first (from the repository root):

```
pip install -e ".[all]"
set INIHOME_WORKBOOK=tests\fixtures\common_schema_v3.xlsx
uvicorn workflow_engine.api.app:create_app_from_env --factory --port 8000
```

Then, in this folder:

```
set INIHOME_BACKEND_URL=http://127.0.0.1:8000
npm run dev
```

Without `INIHOME_BACKEND_URL`, `npm run dev` starts the app on demo data.

| Command | What it does |
|---|---|
| `npm run dev` | Start the Customer app |
| `npm test` | Unit tests, no network: the Customer adapter and the demo engine |
| `npm run test:integration` | Customer app against a running service (needs `INIHOME_BACKEND_URL`) |
| `npm run typecheck` | Check the TypeScript |
| `npm run build` | Production build into `out/` |
| `npm run package` | Linux AppImage: `dist/INIHOME-Customer.AppImage` |
| `npm run launchers` | Add "INIHOME Customer" to the Linux application menu |

| Variable | Meaning |
|---|---|
| `INIHOME_BACKEND_URL` | address of the workflow service. Not set means demo mode |
| `INIHOME_BACKEND_POLL_MS` | how often the app asks the service for changes, default 2000 |
| `INIHOME_DATA_DIR` | folder of the demo file or of `integrated_profile.json` |
| `INIHOME_WHISPER_MODEL`, `INIHOME_WHISPER_CLI` | speech model and program for voice |

If Electron itself is missing after `npm install` (npm can skip its download step), run
`node node_modules/electron/install.js` once.

## Demo mode: what to know

Demo mode is the app as it was before the integration. Everything in it is a demo:
journey steps are marked **"demo, to be validated"**; no construction rules, legal
approvals or prices are real; people, plot sizes and catalogue items are made up.

The demo data still contains demo partners (a coordinator, vendors, an architect, labour),
because the demo journeys name who does each step and the Vendors tab lists them. **With
the Partner app removed from this branch nobody can act as those people here**, so a
demo journey moves only as far as the customer's own steps. Use integrated mode to see a
journey move; other roles' steps are then recorded in the service.

## Voice (speech to text)

Voice works fully on this computer. Nothing is sent to the internet.

- Program: whisper.cpp (`whisper-cli`).
- Speech model: `models/ggml-small.bin` in this folder (about 470 MB), from
  `https://huggingface.co/ggerganov/whisper.cpp`.
- The app looks for a `models` folder next to the data folder, inside it, one level
  above, and in this project. Or set `INIHOME_WHISPER_MODEL` and `INIHOME_WHISPER_CLI`.
- English speech becomes English text. With Tamil as the speaking language the model
  translates Tamil speech to English text. Expect mistakes in Tamil.
- If the program or the model is missing, the microphone says so and people type instead.

Words become filled details in one function, `understand(text, fields)` in
`src/shared/voice.ts`. Today it is plain word matching.

## Where the data is

| Mode | File |
|---|---|
| Integrated | the service's database. On this computer only `integrated_profile.json` (names, family, preferences) |
| Demo, `npm run dev` | `data/workflow_data.json` in this folder |
| Demo, packaged AppImage | `data/workflow_data.json` next to the AppImage |
| Either, with `INIHOME_DATA_DIR=/some/folder` | in `/some/folder` |

Next to it are `product_library.json` (the sample catalogue, created on first start) and
`attachments/`. The **Me** tab shows the exact path. In demo mode it also has
**Reset demo data**.

## Folder map

```
data/
  seed/journeys.json      demo journey definitions
models/                   the speech model for voice (not in git)
src/
  shared/                 pure TypeScript, no Electron and no browser code
    types.ts              data shapes, actions, the DataPort interface
    backend/              integrated mode
      client.ts           HTTP client for the workflow service
      mapping.ts          service responses to the shapes the screens use
      integrated.ts       routes each Customer action: service, device profile, or refused
    engine/               demo mode: the TypeScript workflow engine
    seed.ts               builds the demo data from today's date
    library.ts            builds the sample catalogue, search and filters
    voice.ts              understand(text, fields): spoken words to filled details
    strings/en.ts         ALL text shown in the app
  main/                   Electron main process: window, voice
    store.ts              demo mode store (JSON file, lock, watcher)
    backendStore.ts       integrated mode store (polls the service)
  preload/                the small API the UI is allowed to call
  renderer/
    customer.html         the only page
    src/ui/               shared buttons, sheets, icons, formatting, pictures, microphone
    src/customer/         Customer screens
tests/
  backend.unit.test.ts         Customer adapter, no server
  backend.integration.test.ts  Customer adapter against a running service
  engine.test.ts               demo engine
build/                    app icon
scripts/                  launcher script
```

The UI never touches files or the network. It calls only the functions exposed by the
preload script (`DataPort` in `src/shared/types.ts`). The only device permission it gets
is the microphone. To reuse the UI on web or mobile, supply the same functions there.

## Known limits

- No login: anyone can pick any name.
- English only. The language choice is saved but screens stay in English.
- Voice understands simple sentences by word matching. Tamil is less accurate.
- Integrated mode: see the limitations list in `../docs/integration/INTEGRATION_STATUS.md`.
- Demo mode: see "Demo mode: what to know" above.
- Packaging is set up for Linux (AppImage) only.
