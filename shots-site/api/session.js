import { createHandlers } from '../server/handlers.js';
import { blobStore } from '../server/store.js';

const { signIn, signOut } = createHandlers({ store: blobStore });

export const POST = signIn;
export const DELETE = signOut;
