# INIHOME Workflow Engine demo

Two desktop apps that share one JSON file:

- **INIHOME Customer**: onboarding, to-do home, roadmap with parallel tracks, a big sample
  catalogue, family hand-over, vendor booking inside each work, voice input, preferences.
- **INIHOME Partner**: one app for vendor, architect, labour, quality checker and the
  INIHOME coordinator. The screens change with the role.

There is no backend, database or login. Each app asks only for a name. All data lives in
`data/workflow_data.json`. An action in one app shows in the other within a second or two.

> Everything here is a demo. Journey steps are marked **"demo, to be validated"**.
> No construction rules, legal approvals or prices are real. Prices are empty and
> labelled "sample". People, plot sizes and room sizes are made up. The catalogue items
> are numbered placeholders ("Sample marble 0142"), not real products.

## What changed in round 2 (team feedback, 7 Dec 2026)

The customer app is now built for parents' age: larger text by default (Me, Text size),
pictures on every choice, round people pictures on every task.

1. **Roadmap with parallel tracks.** Construction, Home loan and Functions run side by
   side. On a phone the tracks are cards and one road is open; on a wide window all
   roads are drawn next to each other. A step can wait for a step in another track.
2. **Pictures and people.** Options are picture tiles. Each task shows who is on it.
3. **Hand a to-do to family or a friend.** "Ask family or a friend to do this" on a
   choice or document to-do. That person opens the customer app and picks their own
   name. Payments and approvals cannot be handed over.
4. **Big catalogue.** Choosing flooring or paint opens a catalogue of 3,669 sample items
   with search, filters, a saved list and voice.
5. **Vendors inside each work (add-on).** A step can recommend vendors. "Book" inside
   the step books a visit that is linked to that step.
6. **Voice.** A microphone on onboarding, choices, notes, booking, change requests and
   the catalogue. If something is left unfinished, a reminder on the home screen and in
   Updates says what is still needed.
7. **Partner app:** not changed in this round, on request.

## Run it

You need Node.js (installed with Homebrew: `brew install node`). Then, in this folder:

```bash
npm install
```

```bash
npm run dev
```

`npm run dev` opens both apps, each in its own window. Other commands:

| Command | What it does |
|---|---|
| `npm run dev` | Start both apps |
| `npm run dev:customer` | Start only the customer app |
| `npm run dev:partner` | Start only the partner app |
| `npm test` | Run the engine tests (45 tests, no network) |
| `npm run typecheck` | Check the TypeScript |

If Electron itself is missing after `npm install` (npm can skip its download step), run
`node node_modules/electron/install.js` once.

## Package it (Linux)

```bash
npm run package:customer
```

```bash
npm run package:partner
```

Or both at once with `npm run package`. This creates:

- `dist/INIHOME-Customer.AppImage`
- `dist/INIHOME-Partner.AppImage`

To launch without a terminal, do one of these:

- In the Files app, open `dist/` and double-click each AppImage.
- Or run `npm run launchers` once. It adds "INIHOME Customer" and "INIHOME Partner" to
  your application menu. To remove them, delete `inihome-customer.desktop` and
  `inihome-partner.desktop` from `~/.local/share/applications/`.

The packaged apps keep their data in a `data` folder **next to the AppImage files**
(`dist/data/workflow_data.json`). Keep the two AppImages in the same folder so they
share it. If you move them, move them together.

## Voice (speech to text)

Voice works fully on this computer. Nothing is sent to the internet.

- Program: whisper.cpp, installed with `brew install whisper-cpp` (gives `whisper-cli`).
- Speech model: `models/ggml-small.bin` in this folder (about 470 MB), downloaded from
  `https://huggingface.co/ggerganov/whisper.cpp`.
- The app looks for a `models` folder next to the data folder, inside it, one level
  above, and in this project. Or set `INIHOME_WHISPER_MODEL` and `INIHOME_WHISPER_CLI`.
- English speech becomes English text. If the customer picks Tamil as the speaking
  language, the model translates Tamil speech to English text. Expect mistakes in Tamil.
- One answer takes about 2 to 3 seconds on this PC. Recordings stop at 30 seconds.
- Each recording is kept in `data/attachments/` as a voice message.
- If the program or the model is missing, the microphone says so and people type instead.

Words become filled details in one function, `understand(text, fields)` in
`src/shared/voice.ts`. Today it is plain word matching. A small language model can
replace it later, the same way as `decide()`.

## Where the data file is

| How you run | Data file |
|---|---|
| `npm run dev` | `data/workflow_data.json` in this folder |
| Packaged AppImages | `data/workflow_data.json` next to the AppImages |
| Anywhere, if you set `INIHOME_DATA_DIR=/some/folder` | `/some/folder/workflow_data.json` |

Next to it are `product_library.json` (the sample catalogue, created on first start;
replace it with a real list that has the same fields) and `attachments/`.

A data file from the first version of the demo is not deleted: it is renamed to
`workflow_data.v1.backup.json` and fresh demo data takes its place.

The file is created with demo data the first time an app starts. The **Me** tab in either
app shows the exact path, a "Show file in folder" button and **Reset demo data**.
Reset rebuilds the demo from today's date, so the week of availability is always current.

Top-level sections of the file: `file_version` (first, now 2), `meta`, `customers`
(each with `family`), `partners`, `availability`, `catalogue`, `journeys`, `projects`
(tasks, appointments, issues, roadmap progress, saved lists, unfinished drafts),
`preferences`, `notifications`.

## Folder map

```
data/
  workflow_data.json      the one live file (created on first start)
  product_library.json    the sample catalogue (created on first start)
  seed/journeys.json      journey definitions: tracks, stages, steps, who does each step
  attachments/            photos and voice messages
models/                   the speech model for voice
src/
  shared/                 pure TypeScript, no Electron and no browser code
    types.ts              shape of the JSON file, actions, the decide() interface
    seed.ts               builds the demo data from today's date
    library.ts            builds the sample catalogue, search and filters
    voice.ts              understand(text, fields): spoken words to filled details
    strings/en.ts         ALL text shown in both apps
    engine/
      rules.ts            task states, allowed moves, free time, booking
      advance.ts          unlocks steps, raises and clears issues, roadmap status
      decide.ts           decide(context): the "next step" decision (dummy for now)
      validate.ts         checks every decision before it is applied
      actions.ts          every change to the data goes through applyAction()
      selectors.ts        read-only helpers for the screens
  main/                   Electron main process: window, file access, lock, watcher,
                          voice.ts runs the speech program
  preload/                the small API the UI is allowed to call
  renderer/src/
    ui/                   shared buttons, sheets, icons, formatting, pictures (art.tsx),
                          people pictures (people.tsx), microphone (voice.tsx)
    customer/             customer screens
    partner/              partner screens
tests/engine.test.ts      engine tests
build/                    app icons
scripts/                  launcher script
```

The UI never touches files. It can call only these functions, exposed by the preload
script: `getData`, `dispatch(action)`, `onDataChanged`, `resetDemo`, `pickPhoto`,
`readPhoto`, `info`, `showDataFile`, `getLibrary`, `voiceStatus`, `transcribe`. The only
device permission the UI gets is the microphone. To reuse the UI on web or mobile, supply the same
functions over HTTP (see `DataPort` in `src/shared/types.ts`).

## How the engine works

**Task states:** pending, ready, assigned, accepted, in_progress, awaiting_review, done,
blocked, rework, cancelled. Only the moves listed in `TRANSITIONS` (`rules.ts`) are
allowed. Every task records who, when, where and through what medium, plus a history.

**The next-step decision** comes from one function:

```ts
decide(context) -> { action, step, assignee, when, where, medium, reason }
```

Today it is a simple rule: rework first, then the earliest free partner with the right
role and skill. A small language model can replace the body later. Nothing else needs
to change, because every decision goes through `validateDecision()` before it is
applied. An invalid decision changes nothing and shows a message.

**No double booking:** time is booked in one place only (`bookSlot`). It runs on a fresh
copy of the file, inside a lock, and refuses a slot that is not free.

**Safe writes:** every save takes a lock file, re-reads the newest JSON, applies the
change, writes a temporary file, flushes it and renames it over the real file. A reader
never sees a half-written file. Two apps saving at the same moment do not lose each
other's changes (tested with 40 saves from each app at once).

**Errors never fail silently.** Each of these shows a clear message and a next step:
declined task, no one free, missed deadline, failed inspection, invalid input.

## Change things without touching screens

- **Add or edit a journey:** edit `data/seed/journeys.json`, then use Reset demo data.
  Each step has `id`, `title`, `kind` (approval, payment, document, choice, work, supply,
  inspection), `actor_role`, `depends_on`, and optionally `skill`, `category`, `options`
  (for a choice), `checklist` (for an inspection) and `due_in_days`. The screens are built
  from this data.
- **Tracks:** a journey lists `tracks` (id, title, picture) and each stage names its
  `track`. A journey with no tracks is shown as one road. `depends_on` may point to a
  step in another track.
- **Pictures and voice words:** an option can have `art` (picture name, see
  `src/renderer/src/ui/art.tsx`) and `words` (other ways people say it).
- **Big catalogue:** a choice step with `library: "flooring"` opens that part of
  `product_library.json`.
- **Add-on vendors:** a step with `addons: ["tiles_sanitary"]` recommends vendors of that
  category inside the step. `"architect"` recommends architects.
- **Add Tamil:** copy `src/shared/strings/en.ts` to `ta.ts`, translate the values, and
  choose the file by language in `src/shared/strings/index.ts`. Journey and step titles
  take a `ta` value next to `en` in the JSON.
- **Replace decide():** keep the signature in `src/shared/engine/decide.ts`.

## Known limits of this demo

- No login: anyone can pick any name.
- English only. The language choice is saved but screens stay in English.
- Voice understands simple sentences by word matching. It does not hold a conversation.
  Tamil speech is translated by the model and is less accurate than English.
- The app does not read text aloud.
- Family and friends use the same customer app and pick their name. No separate login.
- The catalogue holds sample items only. No real products, no prices.
- The loan and function steps are a first draft, like every other step list.
- The partner app was not changed in round 2.
- Payments are only ticked off. The app takes no money and shows no amounts.
- Availability is in four fixed blocks a day: 9 to 11, 11 to 1, 2 to 4, 4 to 6.
- After 6 pm all of today's blocks are over, so suggestions start from tomorrow.
  The demo reads best during the day.
- Picking a photo uses the system file dialog. It was not part of the automated checks.
- Voice was checked with a computer-generated English voice, not with a person speaking
  and not in Tamil. Try it with real voices before the demo.

## 5-minute demo script

**Before you start (30 seconds, off stage)**

1. Run `npm run dev` (or open both AppImages). Put the two windows side by side.
2. In either app open **Me** and press **Reset demo data**.
3. Customer app: pick **Karthik Subramanian**. Partner app: pick **Meena Rajan** (coordinator).
4. Say one test sentence into the microphone so you know it hears you.

**0:00 Three things at the same time**

- Say: "Karthik is building a house in Pollachi. Construction, the home loan and the
  family functions all go on together."
- Point at the card with three rows: each has a picture, a coloured strip, what is
  going on now and who is on it.
- A pop-up says an approval is needed. Press **Open**.

**0:30 One action in the customer app appears in the partner app**

- Point at the partner window: **Ready to assign** shows one task.
- In the customer app press **Approve**. Within a second the partner app shows a
  second task, **Deliver structure materials**.
- Say: "There is no server. Both apps read and write one JSON file."
- A second pop-up (a late payment) appears. Press **Later**.

**1:00 The roadmap**

- Customer app: open **Roadmap**. Tap **Home loan**, then **Functions**: each track is
  its own road.
- Drag the window wide: all three roads are drawn side by side.
- Tap "Confirm the first loan instalment reached you": **Waiting for** lists what it
  waits for, including "Foundation inspection" from the Construction track.
- Make the window narrow again.

**1:45 Voice and the big catalogue**

- **To-dos**, open **Choose your flooring**. Tap the microphone and say:
  "white marble, polished". Tap again to stop.
- The catalogue opens with Marble, White, Polished already chosen. Say: "These are
  sample items, thousands of them. Real products and prices come later."
- Tap a heart to save one. Close the catalogue.

**2:30 Hand it to the family**

- Press **Ask family or a friend to do this**, pick **Priya Karthik**, press **Ask Priya**.
- **Me**, **Switch person**, pick **Priya Karthik**. A pop-up says Karthik asked her.
  Press **Open**, **Open the catalogue**, tap a sample, **Choose this**.
- Switch back to **Karthik Subramanian**. The bell shows "Priya Karthik chose ...".

**3:30 Book a vendor inside the work, and the reminder**

- **To-dos**, under **In progress** open **Foundation work**. Point at the round picture
  of Selvam and team, then at **Add-on: Book a vendor for this work**. Press **Book**.
- Close the booking without picking a time. The home screen now shows
  "Finish booking with Sri Murugan Building Materials. Still needed: a time".
- Tap it, pick a time, press **Request appointment**.
- Partner app: **Me**, **Switch person**, **Sri Murugan Building Materials**, **Requests**:
  the request is there.

**4:30 Close**

- Say: "Tracks, steps, pictures and add-on vendors are all data, so new journeys need no
  new screens. Voice and the next-step decision each sit behind one function, ready for
  a small language model. The step lists and the catalogue are samples and must be
  validated."
- If there is time: partner app as **Meena Rajan**, press **Assign Sri** on "Deliver
  structure materials" to show the engine suggesting who is free first.
