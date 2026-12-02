import fs from 'node:fs';
import path from 'node:path';
import { GoogleAuth } from 'google-auth-library';

const RUNTIME_RESOURCE_RE =
  /^projects\/([^/]+)\/locations\/([^/]+)\/reasoningEngines\/([^/]+)$/;

/**
 * Resolve shared local bridge secret without hardcoded fallback strings.
 */
export function resolveLocalBridgeSecret(env = process.env) {
  if (env.BRIDGE_SHARED_SECRET && env.BRIDGE_SHARED_SECRET.trim()) {
    return env.BRIDGE_SHARED_SECRET.trim();
  }
  const repoSecretFile = path.resolve(process.cwd(), '..', '.bridge_secret');
  if (fs.existsSync(repoSecretFile)) {
    return fs.readFileSync(repoSecretFile, 'utf8').trim();
  }
  return '';
}

function buildWhatsappEndpointBase(env = process.env) {
  const mode = (env.AGENT_MODE || 'local').trim().toLowerCase();
  if (mode === 'agent_runtime') {
    const resource = (env.AGENT_RUNTIME_RESOURCE || '').trim();
    const match = RUNTIME_RESOURCE_RE.exec(resource);
    if (!match) {
      throw new Error(
        'AGENT_RUNTIME_RESOURCE must match projects/<PROJECT>/locations/<LOCATION>/reasoningEngines/<ID>.'
      );
    }
    const location = match[2];
    return `https://${location}-aiplatform.googleapis.com/reasoningEngines/v1/${resource}/api/whatsapp`;
  }

  const baseUrl = (env.ADK_BASE_URL || 'http://127.0.0.1:8000')
    .trim()
    .replace(/\/+$/, '');
  return `${baseUrl}/whatsapp`;
}

/**
 * Build target `/whatsapp/inbound` endpoint URL for either local dev or
 * deployed Google Agent Platform Runtime (`/api` passthrough).
 */
export function buildInboundUrl(env = process.env) {
  return `${buildWhatsappEndpointBase(env)}/inbound`;
}

/**
 * Build target `/whatsapp/outbound` endpoint URL for proactive confirmations.
 */
export function buildOutboundUrl(env = process.env) {
  return `${buildWhatsappEndpointBase(env)}/outbound`;
}

/**
 * Lightweight client forwarding text & streamed `.ogg` voice notes to ADK
 * and polling proactive outbound notifications (such as payment confirmations).
 */
export function createAdkClient({ env = process.env, fetchImpl = fetch } = {}) {
  const mode = (env.AGENT_MODE || 'local').trim().toLowerCase();
  const inboundUrl = buildInboundUrl(env);
  const outboundUrl = buildOutboundUrl(env);
  const sharedSecret = resolveLocalBridgeSecret(env);

  if (mode === 'local' && !sharedSecret) {
    throw new Error(
      'BRIDGE_SHARED_SECRET is required in local mode. Set BRIDGE_SHARED_SECRET in .env and whatsapp-bridge/.env.'
    );
  }

  const googleAuth =
    mode === 'agent_runtime'
      ? new GoogleAuth({
          scopes: ['https://www.googleapis.com/auth/cloud-platform'],
        })
      : null;

  async function buildAuthHeaders() {
    const headers = {};
    if (sharedSecret) {
      headers['X-Bridge-Secret'] = sharedSecret;
    }
    if (googleAuth) {
      const client = await googleAuth.getClient();
      const tokenResponse = await client.getAccessToken();
      const token =
        typeof tokenResponse === 'string' ? tokenResponse : tokenResponse?.token;
      if (!token) {
        throw new Error('Failed to obtain Google Cloud IAM access token.');
      }
      headers.Authorization = `Bearer ${token}`;
    }
    return headers;
  }

  async function sendInbound({
    senderPhone,
    senderJid,
    messageId,
    text = '',
    voiceFilePath = '',
    mimeType = 'audio/ogg',
  }) {
    const form = new FormData();
    form.set('sender_phone', senderPhone);
    form.set('sender_jid', senderJid);
    form.set('message_id', messageId);
    if (text) {
      form.set('text', text);
    }
    if (voiceFilePath) {
      const cleanMime = (mimeType || 'audio/ogg').split(';')[0].trim();
      const audioBlob = await fs.openAsBlob(voiceFilePath, { type: cleanMime });
      form.set('voice_note', audioBlob, 'voice-note.ogg');
    }

    const headers = await buildAuthHeaders();
    const response = await fetchImpl(inboundUrl, {
      method: 'POST',
      headers,
      body: form,
      signal: AbortSignal.timeout(60_000),
    });

    if (!response.ok) {
      const errBody = await response.text().catch(() => '');
      throw new Error(
        `ADK inbound request failed (${response.status}): ${errBody.slice(0, 200)}`
      );
    }

    return response.json();
  }

  async function fetchOutboundNotifications(limit = 10) {
    const headers = await buildAuthHeaders();
    const response = await fetchImpl(
      `${outboundUrl}?limit=${encodeURIComponent(String(limit))}`,
      {
        method: 'GET',
        headers,
        signal: AbortSignal.timeout(10_000),
      }
    );
    if (!response.ok) {
      const errBody = await response.text().catch(() => '');
      throw new Error(
        `ADK outbound poll failed (${response.status}): ${errBody.slice(0, 200)}`
      );
    }
    const body = await response.json();
    return Array.isArray(body?.notifications) ? body.notifications : [];
  }

  async function ackOutboundNotification(notificationId) {
    const headers = await buildAuthHeaders();
    const response = await fetchImpl(
      `${outboundUrl}/${encodeURIComponent(notificationId)}/ack`,
      {
        method: 'POST',
        headers,
        signal: AbortSignal.timeout(10_000),
      }
    );
    if (!response.ok) {
      const errBody = await response.text().catch(() => '');
      throw new Error(
        `ADK outbound ack failed (${response.status}): ${errBody.slice(0, 200)}`
      );
    }
    return response.json();
  }

  return {
    inboundUrl,
    outboundUrl,
    mode,
    sendInbound,
    fetchOutboundNotifications,
    ackOutboundNotification,
  };
}
