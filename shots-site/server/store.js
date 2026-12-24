import { BlobNotFoundError, get, head, put } from '@vercel/blob';

/** The shots. Private, as everything here: only these functions can open it. */
const NAME = 'shots.json.gz';

export const blobStore = {
  async read() {
    // The CDN may hold an overwritten copy for a minute, so this reads past it.
    const found = await get(NAME, { access: 'private', useCache: false });
    return found?.stream ? Buffer.from(await new Response(found.stream).arrayBuffer()) : null;
  },
  async write(bytes) {
    await put(NAME, bytes, {
      access: 'private',
      allowOverwrite: true,
      contentType: 'application/gzip',
    });
  },
  /** True the first time for a name. The blob store refuses to write it twice, so two at once cannot both win. */
  async useOnce(name) {
    const mark = `used/${name}`;
    try {
      await put(mark, '1', {
        access: 'private',
        allowOverwrite: false,
        contentType: 'text/plain',
      });
      return true;
    } catch (error) {
      const taken = await head(mark).catch((problem) => {
        if (problem instanceof BlobNotFoundError) return null;
        throw problem;
      });
      if (taken) return false;
      throw error;
    }
  },
};
