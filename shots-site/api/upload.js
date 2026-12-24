import { createHandlers } from '../server/handlers.js';
import { blobStore } from '../server/store.js';

export const PUT = createHandlers({ store: blobStore }).upload;
