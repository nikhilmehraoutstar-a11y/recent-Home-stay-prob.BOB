# City hero slideshow image assets

The slideshow templates reference the following **replacement placeholder paths**.
The image files are not included yet, so add licensed images at these exact paths
(or update the `src` / `data-src` values in `app/templates/index.html`).

## All Cities

- `/static/images/slideshows/all-cities-royal-palace-01.webp`
- `/static/images/slideshows/all-cities-heritage-haveli-02.webp`
- `/static/images/slideshows/all-cities-luxury-resort-03.webp`

## Jabalpur

- `/static/images/slideshows/jabalpur-palace-01.webp`
- `/static/images/slideshows/jabalpur-heritage-haveli-02.webp`
- `/static/images/slideshows/jabalpur-luxury-resort-03.webp`

## Image and licensing checklist

- Source original photographs from Unsplash, Pexels, or another source whose current
  license explicitly permits the intended commercial website use.
- Record the original source page URL, creator/photographer, license name, and download
  date for every image before launch. A direct image URL alone is not proof of license.
- Prefer landscape images around 2000 px wide, exported as WebP (or AVIF where your
  deployment/browser support workflow is ready). Aim for an optimized file size.
- Keep the original license/attribution requirements, if any, with your project records.
- Do not use hotel brand logos, watermarked images, or photos whose usage rights are unclear.

The first slide is requested eagerly; the remaining slides use `data-src` and are loaded
when they are first needed. The browser then caches them for subsequent cycles.
