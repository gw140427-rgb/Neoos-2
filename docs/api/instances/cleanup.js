// Vercel route file for POST /api/instances/cleanup.
//
// The gateway handler lives in ../instances.js and dispatches on the
// request path itself. A lone api/instances.js matches only the exact
// collection path, so every subpath (cleanup, {id}, {id}/{action}) used
// to die as a Vercel platform 404 before the handler ever ran. These
// thin route files exist only so the subpaths reach the same handler.
export const config = { maxDuration: 60 };
export { default } from '../instances.js';
