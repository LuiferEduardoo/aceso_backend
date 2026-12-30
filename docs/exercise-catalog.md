# Exercise catalog

A read-only catalog of 507 ready-made exercises with animations. Users search it, add entries to
their own exercises, or link an exercise they already have to show its animation.

It is adapted from [open-exercises-3d](https://github.com/yupipi93/open-exercises-3d) 1.2.0
(CC BY-SA 4.0). Aceso keeps its own copy of the data and the images, so it does not depend on
that project at runtime. Sources, licences and the changes made are in
[`ATTRIBUTION.md`](../src/aceso/gym/infrastructure/catalog/data/ATTRIBUTION.md).

| Part | Where it lives |
|---|---|
| Data | `src/aceso/gym/infrastructure/catalog/data/exercises.json`, shipped inside the package |
| Image manifest (size and SHA-256) | `images.json`, next to the data |
| Images (1,515 files, about 51 MB) | The configured file storage, under `catalog/<version>/` |

There is no catalog table. `exercises.catalog_id` is plain text: if an id ever leaves the catalog,
the exercise keeps working and just shows no catalog images.

## Import the images

The images are not in the repository, so **import them once per environment**, and again after
upgrading to another release. Until then the image URLs answer 404 and the web app shows its
placeholders.

In production, inside the running container (it writes to the storage the API uses):

```bash
docker exec <container> python -I -m aceso.gym.infrastructure.catalog.import_images --dry-run
docker exec <container> python -I -m aceso.gym.infrastructure.catalog.import_images
```

In development. **The target is whatever `.env` configures**, which may be the real bucket; the
first line of the output says where it writes. To use a local folder instead:

```bash
STORAGE_BACKEND=local UPLOAD_DIR=uploads \
  uv run python -I -m aceso.gym.infrastructure.catalog.import_images
```

Start the API with the same two variables so it reads from that folder.

- `--dry-run` reads the storage and reports what is missing, without downloading or writing.
- `--concurrency N` sets the parallel transfers (default 8, up to 32).
- It is safe to repeat or interrupt: files already stored intact are skipped, and missing or
  damaged ones are fetched again.
- Each file must match the manifest's size and hash and be a WebP image, or it is not stored.
- It exits with 1 if any image failed or the storage is not reachable. Run it again to retry.

## Image URLs

`GET /gym/catalog/{catalog_id}/images/{version}/{kind}.webp`, with `kind` one of `thumb`, `card`,
`animation` or `still` (entries with no movement have a `still` instead of an `animation`).

This is the only gym route without authentication: the pictures are open content and `<img>` tags
cannot send the token. It only serves images the catalog lists. The version in the URL allows a
one-year immutable cache.

## Upgrade or rebuild the data

Only needed to move to another upstream release or to change the mapping:

1. In `src/aceso/gym/infrastructure/catalog/build.py`, set `VERSION` and `COMMIT` (the commit the
   tag points to), and adjust the mappings and overrides if needed.
2. Rebuild. It downloads about 55 MB into the work directory and checks every file against the
   pinned commit:

   ```bash
   uv run python -I -m aceso.gym.infrastructure.catalog.build --work-dir /tmp/oe3d
   ```

3. Review the diff, update `ATTRIBUTION.md`, and run the tests.
4. Import the images of the new version in each environment.

Upstream files are untrusted: the scripts only parse or hash them. Keep `-I` in the commands and
use an empty work directory.
