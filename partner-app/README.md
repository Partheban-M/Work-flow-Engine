# INIHOME Partner app

> **This branch holds only the partner app.** The customer app is in the `customer-app`
> branch, and both together are in `mobile-application-frontend`.

```bash
npm install
```

```bash
npm run dev
```

`npm run dev` opens the partner app. `npm run package` builds
`dist/INIHOME-Partner.AppImage`. `npm test` runs the engine tests.

**Running it together with the customer app.** The two apps talk through one file,
`workflow_data.json`. Each copy uses its own `data/` folder by default, so to see an
action in one app appear in the other, start both with the same data folder:

```bash
INIHOME_DATA_DIR="$HOME/inihome-demo-data" npm run dev
```

**What is shared.** `src/shared` (engine, types, all text), `src/main`, `src/preload`
and the common UI pieces are the same code in both app branches. A change to shared
code has to be made in both, or made in `mobile-application-frontend` and copied over.

Everything below was written for the two apps together. Commands such as
`npm run dev:customer`, `npm run dev:partner` and `npm run package:customer` do not
exist in this branch.

---

