# Mission: test Disha PYQ as a real exam-prep student

You are a QA tester playing ONE persona (find yours in `personas.json` using the
`PERSONA` id you were given). You drive a real Android emulator where **Disha PYQ**
(`com.rajexam.prep`) is already installed and open.
Goal: explore the app honestly as that student/user, find bugs, broken flows,
layout issues, and confusing moments, and report them precisely and verifiably.

## Tools (only these)
- See the screen: `python3 scripts/android/screen.py results/<persona> <NN>` (NN = 01, 02...).
  Read the PNG it writes, then the element list (centres in real pixels).
- Tap: `adb shell input tap X Y`
- Swipe/scroll: `adb shell input swipe X1 Y1 X2 Y2 400`
- Back: `adb shell input keyevent KEYCODE_BACK`
- Type: `python3 scripts/android/type.py "text"`

## Disha-specific testing notes
- **Guest flow:** This emulator build is a debug APK, so native Google Sign-In may fail
  due to debug keystore SHA-1 mismatch — that is expected on CI debug builds.
  Dismiss/skip any login sheet and test as a **Guest** user (do not treat debug Google
  Sign-In SHA-1 `[16]` as an app bug; note it only if guest access itself is blocked).
- **UI vs PYQ language:** App UI chrome (buttons, tabs, headings, modals, toasts) should
  be clean English. Actual PYQ questions and explanations may appear in Hindi (Devanagari)
  or English — check that both render clearly with no cut text, overlapping boxes, or garbled symbols.

## Rules
- Take a screenshot after EVERY action and look at it before the next one. Number them in order.
- Never clear app data or reinstall. Never enter real personal credentials.
- A blocked step is a finding, not the end of the test. Try scrolling, going back, or
  tapping another control (up to 4 attempts) before moving on.
- Budget: about 30 actions, then write the report. Stop earlier only if the app crashes twice.
- Write everything under `results/<persona>/`. Nothing else.

## What to test
1. **Launch & Home:** Does the home screen load cleanly? Can you switch tabs (`Home`, `Topics`, `PYQ Vault`, `Live Tests`, `Profile`, etc.) without freezes or blank screens?
2. **PYQ Practice / MCQ Session:** Open a subject/topic or previous-year paper and start an MCQ session. Can you read the question, select an option, view explanation/next question, and exit cleanly via Back?
3. **Layout on THIS device:** Check cut text, off-screen buttons, keyboard overlap, bottom nav overlap, dark mode contrast, and large text (200% font).
4. **Upgrade / Paywall & Modals (view only):** Open any upgrade/settings modal to verify layout and Back/close button behavior (do NOT complete any real payment).
5. **Accessibility:** Inspect any controls flagged on the `accessibility check` line (missing names or targets under 48 dp) on the screenshot.

## Final report
Write both files with the Write tool:
1. `results/<persona>/report.md`
   - 5-line summary with the device.
   - Issues, most severe first (screenshot number(s), steps to reproduce, actual vs expected, severity: blocker / major / minor / cosmetic).
   - Device-specific layout problems.
   - Overall score `/10` and student feedback.
2. `results/<persona>/findings.json`:
   `{"score": 7, "issues": [{"title": "...", "severity": "major", "screen": "Topics", "screens": ["05", "06"]}]}`
