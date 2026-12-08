export default async function handler(req, res) {
  if (req.method !== "POST") return res.status(405).json({ error: { message: "Method not allowed" } });

  const expected = process.env.PROXY_API_KEY;
  if (!expected) return res.status(500).json({ error: { message: "PROXY_API_KEY is not configured" } });

  const auth = req.headers.authorization || "";
  if (auth !== `Bearer ${expected}`) {
    return res.status(401).json({ error: { message: "Invalid API key" } });
  }

  const gatewayKey = process.env.AI_GATEWAY_API_KEY;
  if (!gatewayKey) return res.status(500).json({ error: { message: "AI_GATEWAY_API_KEY is not configured" } });

  const upstream = await fetch("https://ai-gateway.vercel.sh/v1/chat/completions", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Authorization": `Bearer ${gatewayKey}`
    },
    body: JSON.stringify(req.body)
  });

  const body = await upstream.text();
  res.status(upstream.status);
  res.setHeader("Content-Type", upstream.headers.get("content-type") || "application/json");
  res.send(body);
}