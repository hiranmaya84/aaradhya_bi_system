import fs from "fs";
import path from "path";
import express from "express";
import pino from "pino";
import QRCode from "qrcode";
import makeWASocket, {
  Browsers,
  DisconnectReason,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} from "@whiskeysockets/baileys";

const PORT = Number(process.env.PORT || 3000);
const API_KEY = String(process.env.WAHA_API_KEY || "").trim();
const SESSIONS_DIR = process.env.SESSIONS_DIR || "/app/.sessions";

const app = express();
app.use(express.json({ limit: "15mb" }));

app.use((req, res, next) => {
  if (req.path === "/health") return next();
  if (API_KEY) {
    const provided = String(req.headers["x-api-key"] || "").trim();
    if (provided !== API_KEY) {
      return res.status(401).json({ error: "Invalid X-Api-Key" });
    }
  }
  return next();
});

const sessions = new Map();

function getSessionDir(name) {
  const safe = String(name || "default").replace(/[^a-zA-Z0-9_-]/g, "_");
  return path.join(SESSIONS_DIR, safe);
}

async function startSession(name = "default") {
  const existing = sessions.get(name);
  if (existing && (existing.status === "WORKING" || existing.status === "STARTING" || existing.status === "SCAN_QR_CODE")) {
    return existing;
  }

  const sessDir = getSessionDir(name);
  fs.mkdirSync(sessDir, { recursive: true });

  const stateObj = {
    name,
    status: "STARTING",
    qr: null,
    me: null,
    sock: null,
    lastError: null,
  };
  sessions.set(name, stateObj);

  const { state, saveCreds } = await useMultiFileAuthState(sessDir);
  let version;
  try {
    ({ version } = await fetchLatestBaileysVersion());
  } catch {
    version = undefined;
  }

  const sock = makeWASocket({
    version,
    auth: state,
    logger: pino({ level: "warn" }),
    browser: Browsers.ubuntu("Chrome"),
    syncFullHistory: false,
  });
  stateObj.sock = sock;

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      stateObj.qr = qr;
      stateObj.status = "SCAN_QR_CODE";
    }
    if (connection === "open") {
      stateObj.status = "WORKING";
      stateObj.qr = null;
      stateObj.lastError = null;
      const u = sock.user || {};
      stateObj.me = {
        id: u.id || "",
        pushName: u.name || "",
      };
    } else if (connection === "close") {
      const code = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = code === DisconnectReason.loggedOut;
      stateObj.qr = null;
      stateObj.me = null;
      if (loggedOut) {
        stateObj.status = "STOPPED";
        try {
          fs.rmSync(sessDir, { recursive: true, force: true });
        } catch {}
      } else {
        stateObj.status = "STOPPED";
        setTimeout(() => {
          startSession(name).catch(() => {});
        }, 3000);
      }
    }
  });

  return stateObj;
}

app.get("/health", (_req, res) => {
  res.json({ ok: true });
});

app.get("/api/sessions/:session", (req, res) => {
  const name = req.params.session || "default";
  const s = sessions.get(name);
  if (!s) {
    return res.status(404).json({ error: "Session not found" });
  }
  return res.json({ name: s.name, status: s.status, me: s.me });
});

app.post("/api/sessions", async (req, res) => {
  const name = String(req.body?.name || "default");
  try {
    const s = await startSession(name);
    return res.json({ name: s.name, status: s.status, me: s.me });
  } catch (err) {
    return res.status(500).json({ error: String(err?.message || err) });
  }
});

app.post("/api/sessions/:session/start", async (req, res) => {
  const name = req.params.session || "default";
  try {
    const s = await startSession(name);
    return res.json({ name: s.name, status: s.status, me: s.me });
  } catch (err) {
    return res.status(500).json({ error: String(err?.message || err) });
  }
});

app.post("/api/sessions/:session/logout", async (req, res) => {
  const name = req.params.session || "default";
  const s = sessions.get(name);
  try {
    if (s?.sock) {
      await s.sock.logout().catch(() => {});
      try {
        s.sock.end();
      } catch {}
    }
  } finally {
    sessions.delete(name);
    try {
      fs.rmSync(getSessionDir(name), { recursive: true, force: true });
    } catch {}
  }
  return res.json({ ok: true });
});

app.get("/api/:session/auth/qr", async (req, res) => {
  const name = req.params.session || "default";
  const s = sessions.get(name);
  if (!s || !s.qr) {
    return res.status(404).json({ error: "QR not ready yet", status: s?.status || "STOPPED" });
  }
  try {
    const pngBuffer = await QRCode.toBuffer(s.qr, { type: "png", width: 320, margin: 2 });
    res.setHeader("Content-Type", "image/png");
    return res.send(pngBuffer);
  } catch (err) {
    return res.status(500).json({ error: String(err?.message || err) });
  }
});

app.post("/api/sendText", async (req, res) => {
  const name = String(req.body?.session || "default");
  const rawChatId = String(req.body?.chatId || "").trim();
  const text = String(req.body?.text || "");
  const s = sessions.get(name);
  if (!s || s.status !== "WORKING" || !s.sock) {
    return res.status(409).json({ error: `Session '${name}' is not WORKING (status=${s?.status || "STOPPED"})` });
  }
  if (!rawChatId) {
    return res.status(400).json({ error: "chatId is required" });
  }
  const baseJid = rawChatId.replace(/@c\.us$/i, "@s.whatsapp.net");
  try {
    let targetJid = baseJid;
    const phoneDigits = baseJid.split("@")[0];
    if (phoneDigits && typeof s.sock.onWhatsApp === "function") {
      const checks = await s.sock.onWhatsApp(phoneDigits).catch(() => []);
      if (Array.isArray(checks) && checks.length > 0) {
        if (checks[0].exists === false) {
          return res.status(400).json({ error: `Number ${phoneDigits} is not registered on WhatsApp` });
        }
        if (checks[0].jid) {
          targetJid = checks[0].jid;
        }
      }
    }
    const sent = await s.sock.sendMessage(targetJid, { text });
    return res.json({ id: sent?.key?.id || "ok", status: "sent", jid: targetJid });
  } catch (err) {
    console.error("sendText error for", baseJid, err);
    return res.status(500).json({ error: String(err?.message || err) });
  }
});

app.post("/api/sendImage", async (req, res) => {
  const name = String(req.body?.session || "default");
  const rawChatId = String(req.body?.chatId || "").trim();
  const caption = String(req.body?.caption || "");
  const imageBase64 = String(req.body?.imageBase64 || "").trim();
  const mimetype = String(req.body?.mimetype || "image/jpeg").trim();
  const s = sessions.get(name);
  if (!s || s.status !== "WORKING" || !s.sock) {
    return res.status(409).json({ error: `Session '${name}' is not WORKING (status=${s?.status || "STOPPED"})` });
  }
  if (!rawChatId || !imageBase64) {
    return res.status(400).json({ error: "chatId and imageBase64 are required" });
  }
  const baseJid = rawChatId.replace(/@c\.us$/i, "@s.whatsapp.net");
  try {
    let targetJid = baseJid;
    const phoneDigits = baseJid.split("@")[0];
    if (phoneDigits && typeof s.sock.onWhatsApp === "function") {
      const checks = await s.sock.onWhatsApp(phoneDigits).catch(() => []);
      if (Array.isArray(checks) && checks.length > 0) {
        if (checks[0].exists === false) {
          return res.status(400).json({ error: `Number ${phoneDigits} is not registered on WhatsApp` });
        }
        if (checks[0].jid) {
          targetJid = checks[0].jid;
        }
      }
    }
    const buf = Buffer.from(imageBase64, "base64");
    const sent = await s.sock.sendMessage(targetJid, { image: buf, caption, mimetype });
    return res.json({ id: sent?.key?.id || "ok", status: "sent", jid: targetJid });
  } catch (err) {
    console.error("sendImage error for", baseJid, err);
    return res.status(500).json({ error: String(err?.message || err) });
  }
});

if (fs.existsSync(SESSIONS_DIR)) {
  for (const entry of fs.readdirSync(SESSIONS_DIR)) {
    const full = path.join(SESSIONS_DIR, entry);
    if (fs.statSync(full).isDirectory() && fs.existsSync(path.join(full, "creds.json"))) {
      startSession(entry).catch(() => {});
    }
  }
}

app.listen(PORT, "0.0.0.0", () => {
  console.log(`Aaradhya WhatsApp Gateway (Baileys 7) listening on :${PORT}`);
});
