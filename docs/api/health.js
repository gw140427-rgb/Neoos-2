export const config = { maxDuration: 30 };

// AI_BACKEND_URL lets the deployment point at any host (EC2, Render, a container)
// without editing code; the InstaBox address stays as the fallback.
const BACKEND = (process.env.AI_BACKEND_URL || 'https://8091-agrbqrrn23duv6hcwf4exhnyre.instabox.tech').replace(/\/+$/, '');

export default async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  try {
    const r = await fetch(BACKEND + '/health');
    const j = await r.json();
    return res.status(200).json(j);
  } catch (e) {
    return res.status(502).json({ ok: false, error: 'backend_unreachable' });
  }
}
