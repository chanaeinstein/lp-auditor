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

## סיכום מצב (סוף שלב 2)
| בדיקה | תוצאה |
| --- | --- |
| `ruff check` + `ruff format --check` | נקי |
| `pytest` | 337 עברו (291 קודמות + 46 חדשות של ה-API) |
| `npm test` (UI) | 12 עברו |
| `npm run build` (tsc + vite) | עבר |
| `agent.exe` | נבנה ורץ |
| ביקורות אמיתיות | 4 מתוך 10, PROFILE=free, $0 |

## שלב 2.5 - מיזוג `main` (v1.1.0) ותיקוני UI (2.12.2026)

### מיזוג
- `main` מוזג לתוך `feature/desktop`. הקונפליקט היחיד היה ב-`.gitignore` (נשמרו השורות של שני הצדדים, ונוספו `target/`, `binaries/` ו-`gen/` של Tauri).
- הקוד של `main` לא שונה, חוץ מ-hook קטן ואופציונלי: `make_save_report(printer, saver)` ו-`build_graph(..., report_saver=...)`. בלי saver ההתנהגות זהה (ה-CLI לא מעביר saver).

### התאמת ה-API
- ה-guard החדש (`audit` / `question` / `out_of_scope`): אותו `POST /api/audit` מקבל גם שאלה, וה-guard מחליט. התוצאה כוללת `intent`, `outcome` (audited/answered/refused/error) ו-`nodes` (רשימת ה-nodes שרצו).
- `answer_question` ו-`no_report`: התוצאה כוללת `answer` ו-`context` (שורת ה-"Context:" שמחושבת ב-Python, מופרדת מהתשובה).
- `last_report`: ה-Session שומר את הדוח האחרון כמו ה-CLI (גם אם לא נשמר לדיסק), מעביר אותו לכל משימה, ו-`/session/new` מנקה אותו.
- אירוע SSE חדש `rules` אחרי `retrieve_rules`, ולכל אירוע יש `ts` (זמן שרת).
- `ModelTimeoutError` (ה-timeout החדש של `main`) מוחזר כ-504 `timeout` ולא כ-500. הבעיה התגלתה בבדיקה החיה.

### תיקוני UI
| תיקון | איך |
| --- | --- |
| העלאות לא נשמרות בריפו | `%TEMP%\lp-auditor\uploads\<uuid>\<name>` (או `LP_UPLOAD_DIR`). שם הבסיס בלבד, רק `.html`/`.htm` עד 2MB. התיקייה נמחקת כשהמשימה נגמרת (גם ב-New session) |
| Save = הורדה בדפדפן | `GET /api/tasks/{id}/download` מחזיר את הטקסט מהזיכרון (לא קורא קובץ), ורק אחרי Save (אחרת 409). קובץ שהועלה: לא נכתב לדיסק בכלל, והדפדפן מוריד אוטומטית. נתיב מקומי: נשמר ליד הקובץ כמו ב-CLI, ומוצע גם קישור הורדה |
| פאנל "Retrieved for the last ..." | מתעדכן מיד כשה-RAG רץ (אירוע `rules`), גם בשאלה. הכותרת אומרת audit או question |
| זמן ליד השלב | שעון חי ליד השלב שרץ, ומשך סופי ליד שלבים שהסתיימו. השעון נעצר בזמן ההמתנה לתשובת Save |
| שאלה חופשית | הכפתור משתנה ל-Ask, רשימת שלבים של שאלה (`input_guard` -> `retrieve_rules` -> `answer_question`), כרטיס Answer ב-Markdown עם שורת Context נפרדת. אם הניחוש שגוי, רשימת השלבים מתחלפת לפי ה-node שהגיע |
| HTML בתשובה | react-markdown מוחק HTML גולמי, ולכן `<` מחוץ לקוד מוברח (כמו `keep_html_visible` ב-CLI). כך "change `<h1>`" לא נעלם |
| summary | נשמר ב-`Documents\LP Auditor` (או `LP_SUMMARY_DIR`) ולא בתיקיית הריפו או ההתקנה, וגם ניתן להורדה |

### בדיקות חיות (PROFILE=free, **3 ביקורות מתוך 5**, עלות $0)
1. ביקורת לפי נתיב (עותק של `page_a11y.html` בתיקייה זמנית) -> Save: הדוח נשמר ליד העותק, ההורדה החזירה 200 עם `Content-Disposition`.
2. "how do I fix the first issue in the report?": נענה, `Context: rules ...; last audit report`.
3. "why does image alt text matter?": נענה עם Context.
4. שאלה על Python: נדחתה (`refuse`).
5. העלאה -> **נכשלה** ב-timeout של מודל חינמי ב-`write_report` (65 שניות). מכאן התיקון של 504.
6. העלאה שוב -> Save: לא נכתב שום קובץ, תיקיית ה-temp נמחקה, `promo.report.md` הורד.
7. אחרי New session, שאלה על הדוח: `no_report` ("No audit yet"), קריאת מודל אחת (ה-guard).

## שלב 3 - Tauri + בנייה ב-GitHub Actions

### מה נעשה
- `desktop/tauri/src-tauri/` - אפליקציית Tauri v2:
  - `tauri.conf.json`: חלון `LP Auditor` 1280x860, ה-UI מ-`../../ui/dist`, CSP שמתיר רק את `http://127.0.0.1:8765`, installer מסוג NSIS (`currentUser`, בלי הרשאות מנהל), `externalBin: binaries/lp-auditor-server`.
  - `src/main.rs`: מפעיל את השרת כ-sidecar עם `LP_API_PORT=8765` ו-`LP_EXIT_ON_STDIN_EOF=1`, קורא את הפלט שלו (כדי שה-pipe לא יתמלא), ועוצר אותו ב-`RunEvent::Exit`.
  - `capabilities/default.json`: רק `core:default`. ה-UI לא מפעיל פקודות Tauri, הוא מדבר עם השרת ב-HTTP.
  - אייקונים שנוצרו עם `npx tauri icon` מ-`desktop/tauri/app-icon.png` (צויר בסקריפט, בלי תלות חדשה).
- **עצירת השרת**: PyInstaller one-file מריץ שני תהליכים (loader + Python), ו-kill ל-loader לא הורג את הילד. לכן השרת קורא את ה-stdin שלו ויוצא כשמגיע EOF, כלומר כשהאפליקציה נסגרה או נהרגה. נבדק מקומית עם ה-exe: שני תהליכים לפני, אפס תהליכים 0.9 שניות אחרי סגירת ה-stdin.
- ה-UI מזהה שהוא בתוך Tauri (`tauri://` או `tauri.localhost`) ופונה ל-`http://127.0.0.1:8765`. בבדיקת הבריאות הראשונה הוא מנסה שוב עד 15 שניות, כי ה-exe עולה בערך ב-8 שניות.
- `scripts/build_server.ps1`: בונה את ה-UI (אלא אם `-SkipUi`), בונה את `dist\lp-auditor-server.exe` עם PyInstaller (כולל `rules.md`, `models.yaml` וה-UI), ומעתיק ל-`binaries\lp-auditor-server-<target triple>.exe`.
- `.github/workflows/desktop-build.yml`: רץ על `windows-latest` בכל push ל-`feature/desktop` ובהפעלה ידנית. השלבים: Python 3.12 + Node 22, התקנות, ruff + pytest + בדיקות UI, בניית ה-UI, בניית ה-sidecar, Rust stable (עם cache), `npx tauri build --ci`, והעלאת ה-installer כ-artifact בשם `lp-auditor-desktop-windows`. בלי secrets, וההרשאה היא `contents: read` בלבד.

### בדיקות מקומיות
- `build_server.ps1` עבר: `dist\lp-auditor-server.exe` הוא 38.6MB.
- ה-exe מתיקייה זמנית: `/api/health` תקין, ה-UI מוגש ב-`/`, ביקורת בלי מפתח מחזירה 401 `key_missing`, ב-`/api/rag` יש 25 חוקים, והיציאה ב-EOF עובדת (ראה למעלה).
- `tauri.conf.json` עבר בדיקה מול ה-schema של `@tauri-apps/cli` 2.13.0. גם `npx tauri info` קרא אותו. מקומית חסרים רק Rust ו-MSVC Build Tools, ולכן הבנייה עצמה נעשית ב-CI.

### איך מורידים את ה-installer
1. ב-GitHub: **Actions** -> **desktop-build** -> הריצה האחרונה (ירוקה) של `feature/desktop`.
2. בתחתית העמוד, תחת **Artifacts**: `lp-auditor-desktop-windows`. זה קובץ zip שבתוכו `LP Auditor_1.1.0_x64-setup.exe`.
3. או משורת הפקודה: `gh run download --repo chanaeinstein/lp-auditor -n lp-auditor-desktop-windows`.
4. ה-artifact נשמר 30 יום. הרצה חדשה: Actions -> desktop-build -> **Run workflow**.

### אחרי ההתקנה
- ההתקנה היא למשתמש הנוכחי (`%LOCALAPPDATA%\LP Auditor`), בלי הרשאות מנהל. ה-installer לא חתום, ולכן Windows SmartScreen עשוי להזהיר: More info -> Run anyway.
- מפתח: `.env` עם `OPENROUTER_API_KEY=...` (ואפשר גם `PROFILE=free`) בתיקיית ההתקנה ליד `lp-auditor-server.exe`, או הדבקה של המפתח בחלון (נשמר בזיכרון בלבד).
- פורט 8765 חייב להיות פנוי. אם יש `python -m agent.api` פתוח, צריך לסגור אותו קודם.

### הערות על ה-CI
- הריצה הראשונה (`c56b67b`) עברה בלי תיקונים: הבדיקות, ה-sidecar, קימפול ה-Rust והבנייה של Tauri/NSIS. זו הפעם הראשונה ש-`main.rs` קומפל, כי מקומית אין Rust.
- GitHub מזהיר ש-`actions/checkout@v4`, `setup-node@v4`, `setup-python@v5` ו-`upload-artifact@v4` רצים על Node 20, שיוצא משימוש (בינתיים הם מורצים על Node 24). זו אזהרה ולא כשל. כדאי לעדכן לגרסאות הבאות כשיהיה זמן.
- את ה-installer עצמו עדיין לא התקנתי והרצתי. זה השלב הבא: להתקין, לפתוח, ולוודא שהחלון עולה, שה-sidecar מגיב ושהוא נסגר עם האפליקציה.

### בנייה ידנית על מחשב Windows אחר (אם לא רוצים CI)
1. להתקין Git, Python 3.12, Node 22.12 ומעלה.
2. להתקין **Visual Studio Build Tools 2022** עם הרכיב "Desktop development with C++" (כולל MSVC ו-Windows SDK).
3. להתקין Rust: להוריד `rustup-init.exe` מ-https://rustup.rs ולבחור ברירת מחדל (`stable-x86_64-pc-windows-msvc`). לפתוח טרמינל חדש ולוודא ש-`rustc -V` עובד.
4. WebView2 כבר מותקן ב-Windows 10/11.
5. בתיקיית הריפו (ענף `feature/desktop`):
   ```powershell
   py -3.12 -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   powershell -ExecutionPolicy Bypass -File scripts\build_server.ps1
   cd desktop\tauri
   npm ci
   npx tauri build
   ```
6. ה-installer נוצר ב-`desktop\tauri\src-tauri\target\release\bundle\nsis\`. הבנייה הראשונה של Rust לוקחת 5-10 דקות.
7. לפיתוח: `python -m agent.api` לא נדרש, כי ה-sidecar עולה לבד. מריצים `npm --prefix ..\ui run dev` בטרמינל אחד ו-`npx tauri dev` בשני.

## סיכום מצב (סוף שלב 3)
| בדיקה | תוצאה |
| --- | --- |
| `ruff check` + `ruff format --check` | נקי |
| `pytest` | 383 עברו (כולל 57 של ה-API) |
| `npm test` (UI) | 23 עברו |
| `npm run build` | עבר |
| `scripts\build_server.ps1` | נבנה (38.6MB) ונבדק |
| `scripts\build.ps1` (`agent.exe`) | נבנה (38.1MB) ורץ מתיקייה אחרת עם `help` (בלי קריאה למודל) |
| GitHub Actions `desktop-build` | ירוק בריצה הראשונה ([run 46940262207](https://github.com/chanaeinstein/lp-auditor/actions/runs/46940262207), 7:31 דקות). artifact `lp-auditor-desktop-windows` (43MB) נשמר עד 1.1.2027 |
| ביקורות אמיתיות | 3 מתוך 5, PROFILE=free, $0 |

## שלב 4 - עיצוב מחדש של ה-UI למשתמש חדש (3.12.2026)

### מה השתנה
- **פריסה**: כותרת עליונה (שם, תג פרופיל, עלות הסשן, Help / Session summary / New session), שרשור שיחה במרכז, תיבת הודעה בתחתית עם Send, כפתור צירוף, וגרירה ושחרור על כל החלון. מתחת לתיבה מופיע רמז Audit/Question (`looksLikeAudit`: קובץ או נתיב `.html`).
- **מצב ריק**: שורת פתיחה ו-3 דוגמאות. "Audit a sample page" מופיע רק אם השרת מחזיר את `page_a11y` ב-`GET /api/samples`.
- **שאלה**: בועת משתמש ובועת תשובה (Markdown), ומתחתיה שורת Context קטנה ומעומעמת.
- **ביקורת**: כרטיס אחד עם ציון גדול, צ'יפים לפי חומרה, ממצאים מקובצים לפי חומרה (כל ממצא נפתח ל-Where / Why / Fix), תיבת Security notes כשיש `SEC-INJ`, שורת התקדמות אחת ("Writing the report... 26s") עם כפתור details, הערות WARN בצבע ענבר, והדוח המלא בתוך `<details>`.
- **שמירה (HITL)**: כפתורי Save / Don't save בתחתית הכרטיס, עם שורה שמסבירה שדבר לא נכתב עד שבוחרים. `SaveDialog` הוסר.
- **Under the hood**: פאנל ימני סגור כברירת מחדל, עם השלבים והזמנים, הכללים שנשלפו (RAG), המודלים לפי תפקיד וטבלת העלויות.
- **שגיאות**: כרטיס אדום עם הכותרת, ההודעה ושורת "What to do".
- **נגישות**: `lang` ו-`dir` ב-`index.html`, ו-`dir="auto"` על טקסט מהעמוד ומהמודל. יש תוויות לכל פקד, focus גלוי, מלכודת Tab בחלון העזרה, ו-live region להודעות ("The report is ready..."). כותרות ה-Markdown יורדות שתי רמות, כך שבחלון יש h1 אחד.

### API
- אירוע SSE חדש, `findings`, נשלח מיד אחרי `run_checks` (לפני הדוח ולפני ה-interrupt). הוא מכיל `findings` מובנים (rule_id, severity, element, detail, ובנוסף title/why/fix מ-`rules.md`, בלי מודל) ואת `score`. גם ב-`result` נוספו `findings` המועשרים ו-`score`. ה-UI בונה את הכרטיס מהם, וה-Markdown רק מוצג.
- `GET /api/samples` ו-`POST /api/audit/sample {"id"}`: מתקבלים רק מזהים מרשימה קבועה, אף פעם לא נתיב (`../.env` מחזיר 404). הדוגמה רצה כמו קובץ שנגרר: עותק זמני, ואחרי Save הדוח יורד כקובץ, כך ששום דבר לא נכתב לתיקיות האפליקציה.
- `scripts/build_server.ps1` מוסיף את `evals/fixtures/page_a11y.html` ל-`samples/` בתוך ה-exe. ה-installer של Tauri מקבל אותו דרך ה-sidecar.
- `tauri.conf.json`: `dragDropEnabled: false`. בלי זה Tauri תופס את הגרירה, והעמוד לא מקבל אירוע drop.

### בדיקה עצמית (ה-UI שלנו דרך הסוכן, PROFILE=free, $0)
ה-UI הבנוי רונדר לשני מצבים (ריק, וכרטיס ביקורת שמחכה ל-Save) ונשמר כ-HTML בתיקייה זמנית.
- לפני: 18/24 ו-19/24. ממצאים אמיתיים: `A11Y-05` (שדה הקובץ הנסתר בלי label) ו-`SEO-05` (שני h1, כי ה-`#` של הדוח הפך ל-h1). שניהם תוקנו ונוספו להם בדיקות. `A11Y-09` (id כפול) נבע מסקריפט הרינדור ולא מהאפליקציה.
- אחרי: 21/24 בשני המצבים. נשארו `SEO-02` (כותרת קצרה), `SEO-07` (canonical) ו-`SEO-09` (Open Graph). הם עוסקים בתוצאות חיפוש ובשיתוף ברשתות, ולא רלוונטיים לחלון של אפליקציה, ולכן לא שונו.

## סיכום מצב (סוף שלב 4)
| בדיקה | תוצאה |
| --- | --- |
| `ruff check` + `ruff format --check` | נקי |
| `pytest` | 393 עברו (67 של ה-API) |
| `npm test` (UI) | 34 עברו |
| `npm run build` | עבר |
| `scripts\build.ps1` (`agent.exe`) | נבנה (38.1MB) |
| `scripts\build_server.ps1` | נבנה (38.6MB). מתיקייה זמנית: `/api/samples` מחזיר את `page_a11y` מתוך ה-exe, ‏`/` מגיש את ה-UI החדש |
| בדיקה עצמית של ה-UI | 21/24, ‏$0 |

## שלב 5 - בדיקות E2E בדפדפן (4.12.2026)
רשימת הבדיקות הידנית של ה-UI הפכה לבדיקות Playwright (Python, ‏Chromium headless) ב-`tests/e2e/`. הן רצות מול שרת FastAPI אמיתי על 127.0.0.1, שמגיש את ה-UI הבנוי.
- **מודלים מזויפים** (`tests/e2e/fake_llm.py`): עונים לכל node לפי ה-system prompt שלו, כך שהגרף האמיתי רץ מקצה לקצה בלי רשת ובחינם. 26 בדיקות, כ-40 שניות.
- **קבוצת live** (`-m live`): ‏PROFILE=free, שלוש ביקורות (הדוגמה, ‏seo, ‏clean), כולן Don't save. 429 של מודל חינמי מדווח כ-xfail.
- בלי Playwright, ‏Chromium או UI בנוי, הבדיקות מדלגות. כך `pytest` וה-CI לא משתנים.
- צילומי מסך נשמרים ב-`%TEMP%\lp-auditor-e2e\screenshots`.

### באגים שנמצאו ותוקנו
- **כרטיסי שגיאה בלי "What to do"**: רק לחלק מהקודים היה hint. עכשיו העצה שבסוף הודעת השרת (אחרי " - ") מוצגת בשורה נפרדת, ולשאר יש ברירת מחדל.
- **טבלת העלויות ב-Under the hood**: היא גלשה מהפאנל, עמודת Cost נחתכה ושם המודל נשבר באמצע. עכשיו המודל מוצג מתחת לשם ה-node, ויש 4 עמודות שנכנסות לפאנל.
- **עלות הסשן בכותרת**: היא הראתה $0 בזמן שכרטיס הביקורת מחכה ל-Save, ועודכנה רק בסוף המשימה. עכשיו היא מתעדכנת ב-interrupt.
- **"1 model calls"**: תוקן ל-"1 model call".
