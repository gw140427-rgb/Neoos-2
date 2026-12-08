export default async function handler(req, res) {
  if (req.method !== "GET") return res.status(405).json({ error: { message: "Method not allowed" } });

  const upstream = await fetch("https://ai-gateway.vercel.sh/v1/models");
  const body = await upstream.text();

  res.status(upstream.status);
  res.setHeader("Content-Type", "application/json");
  res.send(body);
}