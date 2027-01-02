# Frontend

The website of the fraud investigation platform, built with React, TypeScript and Vite.

| Folder | What it holds |
|---|---|
| `src/pages/` | One file for each screen: cases, case view, new dispute, customer portal, rule tester, users, audit log |
| `src/components/` | Smaller parts that several screens share: answer form, notifications, two-factor setup, AI access keys |
| `src/api.ts` | All calls to the backend, and the sign-in session |
| `src/index.css` | The styles |

```bash
npm install
npm run dev      # http://localhost:5173, talks to the API on :8000
npm run build    # the finished website goes to dist/
```
