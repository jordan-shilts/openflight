import { get, put } from '@vercel/blob';

/** The one object this site keeps. Private: only these functions can open it. */
const NAME = 'shots.json.gz';

export const blobStore = {
  async read() {
    // The CDN may hold an overwritten copy for a minute, so this reads past it.
    const found = await get(NAME, { access: 'private', useCache: false });
    return found?.stream ? Buffer.from(await new Response(found.stream).arrayBuffer()) : null;
  },
  async write(bytes) {
    await put(NAME, bytes, { access: 'private', allowOverwrite: true, contentType: 'application/gzip' });
  },
};
