import { createHandlers } from '../server/handlers.js';
import { blobStore } from '../server/store.js';

export const GET = createHandlers({ store: blobStore }).history;
