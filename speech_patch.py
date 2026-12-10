import io

# Read main.py
f = io.open('main.py', 'r', encoding='utf-8')
c = f.read()
f.close()

# ── 1. Add text_input handler in websocket loop ───────────────────────────────
old = """                if data.get("type") == "stop":
                    break"""

new = """                if data.get("type") == "stop":
                    break
                elif data.get("type") == "text_input":
                    asyncio.create_task(
                        session.handle_user_message(data["text"])
                    )"""

if old in c:
    c = c.replace(old, new)
    print("WS text_input handler added OK")
else:
    print("WS handler pattern not found - check manually")

# ── 2. Replace startSpeechRecognition + add call in onopen ───────────────────

# Remove old single-language startSpeechRecognition if present
import re
c = re.sub(
    r'function startSpeechRecognition\(\).*?window\._sr = r;\s*\}',
    '',
    c,
    flags=re.DOTALL
)

# Add multilingual recognizer before stopCall
NEW_SR = '''
function startSpeechRecognition() {
  if (!('webkitSpeechRecognition' in window) && !('SpeechRecognition' in window)) {
    log('Web Speech API not available — use Chrome', 'warn');
    return;
  }
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;

  // Run 3 recognizers in parallel — Hindi, Marathi, English
  // Whichever returns a final result first wins that turn
  const langs = [
    { code: 'hi-IN', label: 'Hindi' },
    { code: 'mr-IN', label: 'Marathi' },
    { code: 'en-IN', label: 'English' },
  ];

  let lastSent = '';
  let sendLock = false;

  langs.forEach(({ code, label }) => {
    const r = new SR();
    r.continuous = true;
    r.interimResults = true;
    r.lang = code;
    r.maxAlternatives = 1;

    r.onresult = (e) => {
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const transcript = e.results[i][0].transcript.trim();
        if (!transcript) continue;

        if (e.results[i].isFinal) {
          // Deduplicate — all 3 recognizers may fire for same utterance
          if (sendLock || transcript === lastSent) return;
          sendLock = true;
          lastSent = transcript;
          setTimeout(() => { sendLock = false; }, 1500);

          log('You said [' + label + ']: ' + transcript, 'ok');
          if (ws && ws.readyState === 1) {
            ws.send(JSON.stringify({ type: 'text_input', text: transcript }));
          }
          setState('thinking');
          if (interimDiv) { interimDiv.remove(); interimDiv = null; }

        } else {
          // Show interim from any recognizer
          if (!interimDiv) {
            interimDiv = document.createElement('div');
            interimDiv.className = 'msg interim';
            chat.appendChild(interimDiv);
          }
          interimDiv.textContent = '👤 ' + transcript + '... [' + label + ']';
          chat.scrollTop = chat.scrollHeight;
        }
      }
    };

    r.onerror = (e) => {
      if (e.error !== 'no-speech' && e.error !== 'aborted') {
        log(label + ' STT error: ' + e.error, 'warn');
      }
    };

    r.onend = () => { if (isConnected) { try { r.start(); } catch(e){} } };

    try {
      r.start();
      log(label + ' recognizer started', 'ok');
    } catch(e) {
      log(label + ' recognizer failed: ' + e.message, 'warn');
    }
  });
}

'''

c = c.replace('function stopCall() {', NEW_SR + 'function stopCall() {')
print("Multilingual speech recognition added OK")

# ── 3. Add startSpeechRecognition() call in ws.onopen ────────────────────────
if 'startSpeechRecognition();' not in c:
    c = c.replace(
        'await startMic();',
        'await startMic();\n    startSpeechRecognition();'
    )
    print("startSpeechRecognition() call added in onopen OK")
else:
    print("startSpeechRecognition() already called")

# ── Write back ────────────────────────────────────────────────────────────────
io.open('main.py', 'w', encoding='utf-8').write(c)
print("main.py saved OK")
