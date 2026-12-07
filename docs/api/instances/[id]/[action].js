// Vercel route file for POST /api/instances/{id}/{action}
// (start | stop | reboot | exec | extend).
//
// The gateway handler lives in ../../instances.js and dispatches on the
// request path itself. A lone api/instances.js matches only the exact
// collection path, so every subpath used to die as a Vercel platform 404
// before the handler ever ran — the web terminal included. These thin
// route files exist only so the subpaths reach the same handler.
export const config = { maxDuration: 60 };
export { default } from '../../instances.js';
