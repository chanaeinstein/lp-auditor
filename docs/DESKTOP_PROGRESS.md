# התקדמות Track B - Desktop (ענף `feature/desktop`)

מסמך זה מתעדכן בסוף כל שלב. העבודה נעשתה לילה אחד באופן אוטונומי; כל החלטה שלקחתי בלי לשאול כתובה בסעיף "החלטות".

## שלב 0 - בדיקות מקדימות

### סביבה (נבדק ב-30.11.2026)
| כלי | גרסה |
| --- | --- |
| node | v22.12.0 |
| npm | 10.9.0 |
| python | 3.12.0 (גם ב-`.venv`) |
| cargo / rustc | **לא מותקן** (`cargo: command not found`) - לא ניסיתי להתקין |

- Node 22.12 עומד בדרישה של Vite 7 (`^20.19 || >=22.12`), לכן אפשר להשתמש בגרסאות עדכניות.
- בלי Rust אי אפשר לבנות את מעטפת Tauri הלילה. הממשק נבדק בדפדפן מול שרת ה-FastAPI (השרת מגיש גם את ה-UI הבנוי).
- נוצר ענף `feature/desktop`. אף commit לא נעשה ל-`main`, לא נגעתי בתגים או ב-Releases.
- קו בסיס לפני שינוי: `pytest` - 291 עברו, `ruff` נקי.
- לא מצאתי בריפו מסמך של דרישות הקורס ל-Track B. עבדתי לפי התיאור בהוראות (React + Tauri + FastAPI sidecar, UI מעל כל יכולת של ה-CLI, בלי להחליף אותו).

## שלב 1 - שרת FastAPI (`agent/api.py` + `agent/api_session.py`)

### מה נעשה
- `agent/api_session.py` - מחלקת `Session` שהיא התאום של `cli.App`: אותו גרף (`build_graph`), אותו `CostTracker`, אותו גרף `/summary`, אותה היסטוריית משימות (`TaskRecord`). אין שכפול של לוגיקת הסוכן - רק הרצה של הגרף ב-thread ברקע והפיכת שורות `[INFO] Entering Node: ...` לאירועים.
- `agent/api.py` - האפליקציה (`create_app`), מאזינה רק ל-`127.0.0.1` (פורט 8765 או `LP_API_PORT`). הפעלה: `python -m agent.api`.
- שינויים בקוד הסוכן הקיים: **אין**. ה-CLI לא מייבא את ה-API, ולכן `agent.exe` לא משתנה.
- `requirements.txt` - נוספו `fastapi`, `uvicorn`, `python-multipart` (נדרשים רק לשרת ולבדיקות שלו).

### נקודות קצה
| שיטה ונתיב | מה עושה |
| --- | --- |
| `GET /api/health` | מצב: האם יש מפתח (ומאיפה - `env`/`app`), פרופיל, האם הסשן מוכן. המפתח עצמו אף פעם לא מוחזר |
| `GET /api/help` | טקסט העזרה של ה-CLI |
| `POST /api/key` | מפתח מה-UI: נבדק מול OpenRouter (`GET /key`) ונשמר **בזיכרון בלבד** |
| `POST /api/audit` | `{"message": "..."}` כמו שורה ב-CLI, או `{"path": "...", "message": "..."}` - נתיב נבדק מיד (בלי קריאה למודל) |
| `POST /api/audit/upload` | העלאת קובץ HTML (multipart) + הודעה אופציונלית |
| `GET /api/tasks/{id}/events` | SSE: `node`, `node_done`, `log`, `warn`, `report`, `interrupt`, `answer`, `error`, `done`. תומך ב-`Last-Event-ID` וב-`?stop_on_wait=true` |
| `GET /api/tasks/{id}` | תמונת מצב של משימה (סטטוס, שאלה ממתינה, דוח, ממצאים, חוקים שאוחזרו, עלות) |
| `POST /api/tasks/{id}/resume` | `{"approve": true/false}` - התשובה ל-`interrupt()` (Save / Don't save) |
| `GET /api/cost` | עלות לפי node ומודל + סכום + אותה טבלה של `/cost` |
| `GET /api/models` | מודל פעיל לכל תפקיד + fallbacks + judge |
| `POST /api/session/new` | כמו `/new` (משימה שממתינה לתשובה מבוטלת, שום דבר לא נשמר) |
| `GET /api/summary`, `POST /api/summary` | תצוגה מקדימה, והפעלת גרף ה-summary שעוצר ב-`interrupt()` עד אישור |
| `GET /api/rag`, `GET /api/rag/search?q=` | הרחבת RAG: רשימת החוקים, וחיפוש BM25 דטרמיניסטי (בלי מודל) |

### שגיאות
כל שגיאה היא `{"error": {"code", "message"}}` עם אותה הודעה של ה-CLI: 401 (`key_missing`/`key_invalid`), 402 (`no_credit`), 429 (`rate_limit`), 503 (`network`), 504 (`timeout`), 404 (`file_not_found`), 415 (`not_html`), 413 (`file_too_big`), 409 (`busy`/`waiting_for_answer`/`budget_exceeded`). שגיאה לא צפויה מחזירה 500 עם הודעה כללית, והפרטים נכתבים ל-log בלבד.

### החלטות
1. **מבנה התיקיות**: השרת ב-`agent/api.py` (קובץ נוסף בתוך `agent/`, כמו שהכללים מתירים) ולא ב-`desktop/server/`, כדי שישתמש באותו import של החבילה ובאותו `.venv`.
2. **SSE דרך GET נפרד** (`/api/tasks/{id}/events`) ולא כתגובה ל-POST, כדי שה-UI ישתמש ב-`EventSource` רגיל. האירועים נשמרים במשימה, כך שלקוח שמתחבר מאוחר מקבל הכול.
3. **אבטחה מקומית**: השרת מאזין רק ל-`127.0.0.1`. כל בקשה שמשנה משהו (POST) חייבת header ‏`X-LP-Auditor: 1`, ו-CORS פתוח רק ל-Vite dev ול-Tauri. כך אתר זר בדפדפן לא יכול להפעיל ביקורות. נוספו גם headers של CSP ו-`nosniff`.
4. **העלאת קובץ**: נשמרת בתיקייה אקראית (`uploads/<uuid>/`, או `LP_UPLOAD_DIR`). נשמר רק שם הבסיס של הקובץ (`../` נחתך), ורק `.html`/`.htm` עד 2MB. זו הכתיבה היחידה שקורית לפני `interrupt()`: זה קלט ולא פלט, והסוכן קורא קבצים רק לפי נתיב. הדוח עצמו נכתב רק אחרי אישור.
5. **נתיב מקומי**: כמו ב-CLI, אפשר לבדוק כל קובץ `.html` במחשב. זה הפיצ'ר עצמו, והגבול הוא הסיומת והגודל של `load_page`.
6. **משימה אחת בכל פעם** (כמו ה-CLI): ביקורת חדשה בזמן שאחרת רצה או ממתינה לתשובה מחזירה 409.
7. מפתח מ-`.env` נבדק מול OpenRouter כשהסשן נבנה (כמו בהפעלת ה-CLI). מפתח מה-UI נבדק לפני שהוא נשמר.

### איך בודקים
```powershell
.venv\Scripts\python -m pytest tests/test_api.py -q      # 46 בדיקות, LLM מדומה
$env:PROFILE="free"; .venv\Scripts\python -m agent.api   # ואז http://127.0.0.1:8765/docs
```
- נבדק מול מודל אמיתי (PROFILE=free, **ביקורת 1 מתוך 10**): `page_a11y.html` דרך `POST /api/audit`. כל 8 ה-nodes הגיעו ב-SSE, הגרף עצר בשאלה, הדוח כלל 14 ממצאים כולל `SEC-INJ`, ה-evaluator עבר. אחרי `resume` עם `approve: true` הדוח נשמר. עלות: `$0` (תיאורטית `$0.005`), 4 קריאות.
- נבדק גם: POST בלי ה-header מחזיר 403, ונתיב שלא קיים מחזיר 404 JSON מיד.

### מה נשאר / בעיות
- אין. (הערה: `anyio` מציג DeprecationWarning מתוך `starlette.testclient`, לא מהקוד שלנו.)

## שלב 2 - ממשק React (`desktop/ui/`, Vite + TypeScript)

### מה נעשה
- גרסאות (מוצמדות בדיוק ב-`package.json`): React 19.3.1, Vite 8.4.0, TypeScript 6.0.3, react-markdown 10.1.0 + remark-gfm, Vitest 5.1.2, Testing Library, jsdom 26.1.0 (jsdom 31 דורש Node 22.22, ולכן לא נבחר).
- ממשק באנגלית עם כל הדרישות:
  - **תיבת הודעה וכפתור Audit** (גם Ctrl+Enter), **גרירת קובץ `.html`** או "Choose file". קובץ שאינו HTML או גדול מ-2MB נדחה עוד לפני שליחה לשרת.
  - **רשימת שלבים חיה**: כל node נדלק כשנכנסים אליו (SSE). שלב ממתין מסומן "Waiting for your answer", שלב שלא הגיעו אליו מסומן כדילוג, וסבב תיקון של ה-writer מוצג כ-`×2`.
  - **הדוח מוצג כ-Markdown** (react-markdown, בלי `innerHTML`, כך ש-HTML מתוך הדף הנבדק לא מורץ), עם כפתור Copy Markdown.
  - **דיאלוג שמירה (HITL)**: Save / Don't save. הדיאלוג צמוד לפינה ולא חוסם, כך שאפשר לקרוא את הדוח לפני ההחלטה. ל-summary יש דיאלוג מלא עם הטקסט.
  - **פאנל עלות** אחרי כל משימה (סכומים + טבלה לפי node ומודל), וכפתור "Full session table" (= `/cost`).
  - **אייקון Help (?)** שפותח מדריך קצר.
  - **שדה API key** כשאין מפתח (או כשהמפתח נדחה). המפתח נשמר בזיכרון בלבד.
  - **הודעות שגיאה ברורות**: כותרת לפי קוד השגיאה + ההודעה של השרת + סטטוס HTTP, והודעה מיוחדת כשהשרת לא רץ.
  - **פאנל צד "Extensions: RAG"**: מספר החוקים ושיטת האחזור, אילו חוקים אוחזרו בביקורת האחרונה, חיפוש BM25 בבסיס החוקים, ורשימת כל החוקים. מתחתיו כרטיס Models (= `/models`).
  - כפתורי **Session summary** (= `/summary`, עם אישור) ו-**New session** (= `/new`).
- השרת מגיש את ה-UI הבנוי (`desktop/ui/dist`) בכתובת `/`, כך שאפשר לעבוד בדפדפן גם בלי Tauri.
- `desktop/README.md` - הוראות הרצה באנגלית.

### החלטות
1. **ניסיתי Vitest 4 ולא נשארתי בו.** Vitest 5 נכשל בהתחלה עם "failed to find the runner". הסיבה לא הייתה הגרסה: כשה-shell מתחיל ב-`c:\` (אות קטנה) ו-Node פותר מודולים ל-`C:\`, Vitest טוען שני עותקים של עצמו. הפתרון: `scripts/vitest.mjs` מריץ את Vitest מנתיב עם אות כונן גדולה, ו-`npm test` עובר מכל shell. חזרתי ל-Vitest 5, שמותקן נקי בלי `legacy-peer-deps`.
2. ה-UI קורא לשרת באותו origin (dev proxy או השרת שמגיש את ה-UI). לבנייה של Tauri מגדירים `VITE_API_BASE=http://127.0.0.1:8765`.
3. הדיאלוג של שמירת דוח אינו modal כדי שהמשתמשת תוכל לגלול ולקרוא את הדוח.

### איך בודקים
```powershell
cd desktop\ui; npm install; npm test; npm run build    # 12 בדיקות UI עם שרת ו-EventSource מדומים
cd ..\..; $env:PROFILE="free"; .venv\Scripts\python -m agent.api   # ואז http://127.0.0.1:8765
```
- **בדיקה חיה בדפדפן** (Chrome headless שכבר מותקן, מופעל דרך DevTools Protocol): הקלדת `audit ...page_a11y.html`, השלבים נדלקו אחד אחד, הדיאלוג הופיע, נלחץ Don't save, ואז הופיעו "Report not saved.", הדוח (14 ממצאים + Security notes), צ'יפים של RAG וטבלת עלות. צילומי המסך נשארו רק בתיקייה זמנית ולא נכנסו לריפו.
- בדיקות חיות נוספות דרך ה-API: העלאת קובץ + Don't save, שאלה מחוץ לתחום (נדחתה), summary עם Don't save, `/session/new`, חיפוש RAG.
- **מונה ביקורות אמיתיות: 4 מתוך 10** (שלב 1: 1, שלב 2: 3; ובנוסף קריאת guard אחת לשאלה מחוץ לתחום). הכול ב-PROFILE=free, עלות $0.
- `agent.exe` נבנה מחדש (ראה למטה) - ה-CLI לא מייבא את ה-API.

### מה נשאר / בעיות
- **Tauri לא נבנה** - אין Rust/cargo במחשב. השלב הבא: `src-tauri` שמפעיל את השרת כ-sidecar (PyInstaller של `agent/api.py`) ופותח חלון על ה-UI.
- לא בדקתי את ה-UI בגודל מסך של טלפון מעבר ל-CSS הרספונסיבי (פריסה של עמודה אחת מתחת ל-900px).

### בניית agent.exe (סוף הלילה)
- `scripts\build.ps1` עבר. `dist\agent.exe` הוא 39.9MB, ואין בו `fastapi`/`uvicorn` (נבדק ב-`build/agent/xref-agent.html`).
- הרצה מתיקייה אחרת עם `help` ו-`/quit` עבדה. שים לב: ה-exe קרא את `dist\.env` הקיים, שבו `PROFILE=paid`. לא נעשתה אף קריאה למודל ולא שיניתי את הקובץ.

## סיכום מצב
| בדיקה | תוצאה |
| --- | --- |
| `ruff check` + `ruff format --check` | נקי |
| `pytest` | 337 עברו (291 קודמות + 46 חדשות של ה-API) |
| `npm test` (UI) | 12 עברו |
| `npm run build` (tsc + vite) | עבר |
| `agent.exe` | נבנה ורץ |
| ביקורות אמיתיות | 4 מתוך 10, PROFILE=free, $0 |
