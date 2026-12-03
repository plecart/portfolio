/**
 * La galerie de la fiche (spec §3.2, §4.4, §6.2, §6.3 ; issues #170, #289) : ses images, ses
 * commandes et ce qu'elle tient du panneau, aux deux largeurs. Toutes les images d'une fiche
 * partagent leur fichier ; la légende, l'accessibilité et la position disent laquelle est montrée.
 */
import type { Locator, Page } from '@playwright/test'
import { API_ORIGIN, expect, holdRequests, serveProjects, test } from './api.ts'
import { resolveAll, settle } from './css.ts'
import {
  arriveAt,
  CAPTIONS,
  center,
  closeButton,
  COVER,
  expandButton,
  expectNoOverflow,
  expectNoViolations,
  expectPanelBox,
  ficheProject,
  freezeAnimations,
  gallery,
  galleryVideo,
  launchVideo,
  LONG_DESCRIPTION,
  nextImage,
  openViewer,
  panel,
  penDrag,
  playButton,
  playState,
  previousImage,
  readingColumn,
  THREE_IMAGES,
  VIDEO_CAPTION,
  VIDEO_FIRST,
  viewer,
} from './project.ts'
import { buildImage, buildVideo, FILES_ORIGIN } from './projects.ts'
import { COLUMN_VIEWPORT, watchTransitions } from './table.ts'

const PHONE_VIEWPORT = { width: 400, height: 800 }

const frame = (page: Page) => page.locator('.project-gallery-frame')
const bar = (page: Page) => page.locator('.project-gallery-bar')
const caption = (page: Page) => page.locator('.project-gallery-caption')
const counter = (page: Page) => page.locator('.project-gallery-counter')

/** Attend une image montrée : posée dans le cadre, légendée, comptée, seule exposée. */
async function expectImage(page: Page, position: number, count = CAPTIONS.length) {
  const image = gallery(page).getByRole('img')

  await expect(image).toHaveAccessibleName(CAPTIONS[position])
  await expect(caption(page)).toHaveText(CAPTIONS[position])
  await expect(counter(page)).toHaveText(`${position + 1} / ${count}`)
  await expect(counter(page)).toHaveAttribute('aria-live', 'polite')
  await expect
    .poll(async () => {
      const { x } = (await frame(page).boundingBox())!
      return Math.round((await image.boundingBox())!.x - x)
    })
    .toBe(0)
}

/** Les légendes des images de la piste, montrée ou non. */
const trackCaptions = (page: Page) =>
  page
    .locator('.project-gallery-image')
    .evaluateAll((images: HTMLImageElement[]) => images.map(({ alt }) => alt))

/** Attend le cadre sans flèches : ni « Image précédente » ni « Image suivante » dans l'arbre. */
async function expectNoArrows(page: Page) {
  await expect(previousImage(page)).toHaveCount(0)
  await expect(nextImage(page)).toHaveCount(0)
}

/** Attend le cadre sans commande : ni flèches ni compteur. */
async function expectNoCommands(page: Page) {
  await expectNoArrows(page)
  await expect(counter(page)).toHaveCount(0)
}

/**
 * → au clavier, depuis « Fermer la fiche » : hors de la vidéo, il change d'élément, même pendant sa
 * lecture, qui retire les flèches (#322).
 */
async function nextByKey(page: Page) {
  await closeButton(page).focus()
  await page.keyboard.press('ArrowRight')
}

/**
 * Consigne les touches à partir de maintenant : l'écouteur de la page, posé avant, a déjà joué.
 *
 * @returns De quoi lire si chacune a été annulée.
 */
async function watchKeys(page: Page) {
  const keys = await page.evaluateHandle(() => {
    const seen: boolean[] = []
    addEventListener('keydown', (event) => seen.push(event.defaultPrevented))
    return seen
  })
  return () => keys.jsonValue()
}

/** Les défilements de tout ce qui peut défiler : la page, le panneau, la colonne. */
const scrollOffsets = (page: Page) =>
  page.evaluate(() =>
    [document.documentElement, ...document.querySelectorAll('.project-panel, .project-scroll')].map(
      ({ scrollLeft, scrollTop }) => [scrollLeft, scrollTop],
    ),
  )

/** Un doigt posé au centre du cadre, déplacé en quatre temps, puis levé ou annulé. */
async function touch(page: Page, dx: number, dy: number, end: 'touchEnd' | 'touchCancel') {
  const start = await center(frame(page))
  const client = await page.context().newCDPSession(page)
  const send = (type: 'touchStart' | 'touchMove' | 'touchEnd' | 'touchCancel', step: number | null) =>
    client.send('Input.dispatchTouchEvent', {
      type,
      touchPoints:
        step === null ? [] : [{ x: start.x + (dx * step) / 4, y: start.y + (dy * step) / 4 }],
    })

  await send('touchStart', 0)
  for (const step of [1, 2, 3, 4]) await send('touchMove', step)
  await send(end, null)
  await client.detach()
}

test.beforeEach(async ({ page, isMobile }) => {
  await page.setViewportSize(isMobile ? PHONE_VIEWPORT : COLUMN_VIEWPORT)
})

test.describe('à trois images', () => {
  test.beforeEach(async ({ page }) => {
    await arriveAt(page, { gallery: THREE_IMAGES, description: LONG_DESCRIPTION })
  })

  test('Fermer reste le premier arrêt, et la première image est montrée', async ({ page }) => {
    await expect(closeButton(page)).toBeFocused()
    await expectImage(page, 0)
  })

  test('les flèches bouclent dans les deux sens', async ({ page }) => {
    await previousImage(page).click()
    await expectImage(page, 2)

    await nextImage(page).click()
    await expectImage(page, 0)

    await nextImage(page).click()
    await expectImage(page, 1)
    await expectNoViolations(page)
  })

  test('une image glisse en 240 ms, par la courbe --ease-out', async ({ page }) => {
    const transitions = await watchTransitions(page)

    await nextImage(page).click()
    await settle(page)

    const [curve] = await resolveAll(page, [['transition-timing-function', 'var(--ease-out)']])
    expect(await transitions('project-gallery-track')).toEqual([
      { layer: 'project-gallery-track', property: 'translate', duration: '0.24s' },
    ])
    await expect(page.locator('.project-gallery-track')).toHaveCSS('transition-timing-function', curve)
  })

  for (const [name, focus] of [
    ['Fermer', (page: Page) => closeButton(page).focus()],
    ['une flèche', (page: Page) => nextImage(page).focus()],
    ['la colonne de lecture', (page: Page) => readingColumn(page).focus()],
  ] as const) {
    test(`← et → depuis ${name} changent d’image, sans autre effet`, async ({ page }) => {
      await focus(page)
      const keys = await watchKeys(page)
      const [url, offsets] = [page.url(), await scrollOffsets(page)]

      await page.keyboard.press('ArrowLeft')
      await expectImage(page, 2)

      await page.keyboard.press('ArrowRight')
      await expectImage(page, 0)

      expect(await keys()).toEqual([true, true])
      expect(page.url()).toBe(url)
      expect(await scrollOffsets(page)).toEqual(offsets)
    })
  }

  for (const modifier of ['Alt', 'Control', 'Meta', 'Shift']) {
    test(`${modifier}+← garde son sens natif`, async ({ page }) => {
      const keys = await watchKeys(page)

      await page.keyboard.press(`${modifier}+ArrowLeft`)

      expect(await keys()).toEqual([false, false])
      await expectImage(page, 0)
    })
  }
})

test('en mouvement réduit, l’image change sans glisser', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await arriveAt(page, { gallery: THREE_IMAGES })
  const transitions = await watchTransitions(page)

  await nextImage(page).click()

  await expectImage(page, 1)
  expect(await transitions('project-gallery-track')).toEqual([])
})

test.describe('le balayage', () => {
  test.use({ hasTouch: true })

  test.beforeEach(async ({ page }) => {
    await arriveAt(page, { gallery: THREE_IMAGES, description: LONG_DESCRIPTION })
  })

  test('39 px ne change rien, 41 px change d’image, dans les deux sens', async ({ page }) => {
    await touch(page, -39, 0, 'touchEnd')
    await expectImage(page, 0)

    await touch(page, -41, 0, 'touchEnd')
    await expectImage(page, 1)

    await touch(page, 41, 0, 'touchEnd')
    await expectImage(page, 0)
    await expect(viewer(page)).toHaveCount(0)
  })

  test('un frémissement vertical ne change pas d’image, et fait défiler le panneau', async ({
    page,
    isMobile,
  }) => {
    await touch(page, 10, -80, 'touchEnd')

    await expectImage(page, 0)
    if (isMobile) {
      await expect.poll(() => panel(page).evaluate(({ scrollTop }) => scrollTop)).toBeGreaterThan(0)
    }
  })

  test('un geste annulé est oublié : un pointeur qui se lève ensuite ne l’achève pas', async ({
    page,
  }) => {
    await touch(page, -60, 0, 'touchCancel')

    const [outside, inside] = [await center(bar(page)), await center(frame(page))]
    await page.mouse.move(outside.x, outside.y)
    await page.mouse.down()
    await page.mouse.move(inside.x - 60, inside.y)
    await page.mouse.up()

    await expectImage(page, 0)
  })

  test('une souris ne balaie pas', async ({ page }) => {
    const { x, y } = await center(frame(page))

    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x - 100, y)
    await page.mouse.up()

    await expectImage(page, 0)
    // Un glissé n'est pas un clic : il n'ouvre pas la couche plein écran (#243).
    await expect(viewer(page)).toHaveCount(0)
  })

  test('un stylet balaie', async ({ page }) => {
    const start = await center(frame(page))

    await penDrag(page, start, { x: start.x - 60, y: start.y })

    await expectImage(page, 1)
    await expect(viewer(page)).toHaveCount(0)
  })
})

test.describe('la couverture ne se montre que sans autre image prête', () => {
  test('la couverture, puis deux images : la galerie montre les deux, « 1 / 2 » puis « 2 / 2 »', async ({
    page,
  }) => {
    const [first, second] = CAPTIONS.map((text) => buildImage('fiche', text))
    await arriveAt(page, { gallery: [COVER, first, second] })

    await expectImage(page, 0, 2)
    expect(await trackCaptions(page)).toEqual(CAPTIONS.slice(0, 2))

    await nextImage(page).click()
    await expectImage(page, 1, 2)
  })

  test('la couverture, puis une image : la galerie ne montre qu’elle, sans flèches ni compteur', async ({
    page,
  }) => {
    await arriveAt(page, { gallery: [COVER, buildImage('fiche', CAPTIONS[0])] })

    await expectNoCommands(page)
    expect(await trackCaptions(page)).toEqual([CAPTIONS[0]])
    await expect(caption(page)).toHaveText(CAPTIONS[0])
  })

  for (const [name, others] of [
    ['seule', []],
    ['et une image en échec', [buildImage('fiche', 'Échec', 'failed')]],
  ] as const) {
    test(`la couverture ${name} : la galerie la montre, sans flèches ni compteur, la barre garde la légende`, async ({
      page,
    }) => {
      await arriveAt(page, { gallery: [COVER, ...others] })
      const keys = await watchKeys(page)

      await page.keyboard.press('ArrowLeft')

      await expectNoCommands(page)
      await expect(caption(page)).toHaveText(COVER.caption)
      await expect(gallery(page).getByRole('img')).toHaveAccessibleName(COVER.caption)
      expect((await bar(page).boundingBox())!.height).toBe(20)
      expect(await keys()).toEqual([false])
      await expectNoViolations(page)
    })
  }
})

test.describe('les images prêtes seules comptent', () => {
  test('après la couverture, trois images dont une en attente : « 1 / 2 », et la boucle ne la voit pas', async ({
    page,
  }) => {
    await arriveAt(page, {
      gallery: [
        COVER,
        buildImage('fiche', CAPTIONS[0]),
        buildImage('fiche', 'En attente', 'pending'),
        buildImage('fiche', CAPTIONS[1]),
      ],
    })

    await expectImage(page, 0, 2)

    await nextImage(page).click()
    await expectImage(page, 1, 2)

    await nextImage(page).click()
    await expectImage(page, 0, 2)
  })

  for (const [name, images] of [
    ['une galerie vide', []],
    ['deux images en attente', ['Une', 'Deux'].map((text) => buildImage('fiche', text, 'pending'))],
  ] as const) {
    test(`${name} : le carré --line, la barre vide, le panneau tenu`, async ({ page }) => {
      await arriveAt(page, { gallery: [...images] })
      const [line] = await resolveAll(page, [['background-color', 'var(--line)']])
      const { width } = (await frame(page).boundingBox())!

      await expectNoCommands(page)
      await expect(gallery(page).getByRole('img')).toHaveCount(0)
      await expect(frame(page)).toHaveCSS('background-color', line)
      await expect(bar(page)).toHaveText('')
      expect((await frame(page).boundingBox())!.height).toBe(width)
      expect((await bar(page).boundingBox())!.height).toBe(20)
      await expectPanelBox(page)
      await expectNoViolations(page)
    })
  }
})

test.describe('les repères de §3.2 et §4.4', () => {
  test('le carré, la barre et les marges du panneau', async ({ page, isMobile }) => {
    await arriveAt(page, { gallery: THREE_IMAGES })
    const [side, inset] = isMobile ? [384, 8] : [594, 10]
    const { x: panelX, y: panelY } = (await panel(page).boundingBox())!

    expect(await frame(page).boundingBox()).toEqual({
      x: panelX + inset,
      y: panelY + inset,
      width: side,
      height: side,
    })
    expect(await bar(page).boundingBox()).toEqual({
      x: panelX + inset,
      y: panelY + inset + side + 8,
      width: side,
      height: 20,
    })
  })

  test('l’image tient entière dans le carré', async ({ page }) => {
    await arriveAt(page, { gallery: THREE_IMAGES })

    await expect(gallery(page).getByRole('img')).toHaveCSS('object-fit', 'contain')
    await expect(gallery(page).getByRole('img')).toHaveAttribute('loading', 'lazy')
  })

  test('le cadre laisse le défilement vertical et le pincement au navigateur', async ({ page }) => {
    await arriveAt(page, { gallery: THREE_IMAGES })

    await expect(frame(page)).toHaveCSS('touch-action', 'pan-y pinch-zoom')
  })

  test('les flèches : 36 px, rondes, centrées, à 8 px des bords', async ({ page }) => {
    await arriveAt(page, { gallery: THREE_IMAGES })
    const box = (await frame(page).boundingBox())!
    const middle = box.y + box.height / 2 - 18

    expect(await previousImage(page).boundingBox()).toEqual({
      x: box.x + 8,
      y: middle,
      width: 36,
      height: 36,
    })
    expect(await nextImage(page).boundingBox()).toEqual({
      x: box.x + box.width - 44,
      y: middle,
      width: 36,
      height: 36,
    })
    for (const arrow of [previousImage(page), nextImage(page)]) {
      await expect(arrow).toHaveCSS('border-radius', '50%')
      await expect(arrow.locator('svg')).toHaveAttribute('aria-hidden', 'true')
      expect(await arrow.locator('svg').boundingBox()).toMatchObject({ width: 18, height: 18 })
    }
  })

  test('les pastilles posées sur la photo : --paper à 57 % sous un flou de 8 px, icône --ink', async ({
    page,
  }) => {
    // « Fermer la fiche », les flèches et « Lire la vidéo » sur l'aperçu d'une vidéo ; « Agrandir
    // l'image » sur l'image voisine.
    await arriveAt(page, { gallery: VIDEO_FIRST })
    const [tint, ink] = await resolveAll(page, [
      ['background-color', 'color-mix(in srgb, var(--paper) 57%, transparent)'],
      ['color', 'var(--ink)'],
    ])
    const expectPastilles = async (pastilles: Locator[]) => {
      for (const pastille of pastilles) {
        await expect(pastille).toHaveCSS('background-color', tint)
        await expect(pastille).toHaveCSS('backdrop-filter', 'blur(8px)')
        await expect(pastille).toHaveCSS('color', ink)
      }
    }

    await expectPastilles([closeButton(page), previousImage(page), nextImage(page), playButton(page)])
    await nextImage(page).click()
    await expectPastilles([expandButton(page)])
  })

  test('la barre : 13 px --ink-2, chiffres tabulaires, légende à gauche, compteur à droite', async ({
    page,
  }) => {
    await arriveAt(page, { gallery: THREE_IMAGES })
    const [ink2] = await resolveAll(page, [['color', 'var(--ink-2)']])
    const box = (await bar(page).boundingBox())!

    await expect(bar(page)).toHaveCSS('color', ink2)
    await expect(bar(page)).toHaveCSS('font-size', '13px')
    await expect(counter(page)).toHaveCSS('font-variant-numeric', 'tabular-nums')
    expect((await caption(page).boundingBox())!.x).toBe(box.x)
    const counterBox = (await counter(page).boundingBox())!
    expect(counterBox.x + counterBox.width).toBe(box.x + box.width)
  })

  /** Une légende de 50 caractères, la borne de §7, sur douze images après la couverture. */
  const LONGEST_CAPTION = 'Écran de suivi des expéditions, vue par entrepôts.'
  const TWELVE_LONG_CAPTIONS = [
    COVER,
    ...Array.from({ length: 12 }, () => buildImage('fiche', LONGEST_CAPTION)),
  ]

  test('une légende de 50 caractères tient sur la barre, compteur à deux chiffres compris', async ({
    page,
  }) => {
    expect(LONGEST_CAPTION).toHaveLength(50)
    await arriveAt(page, { gallery: TWELVE_LONG_CAPTIONS })

    await page.keyboard.press('ArrowLeft')

    await expect(counter(page)).toHaveText('12 / 12')
    await expectNoOverflow(caption(page))
    expect((await bar(page).boundingBox())!.height).toBe(20)
  })

  test('sous 400 px, la légende longue n’élargit ni le carré ni le panneau', async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, 'téléphone')
    await page.setViewportSize({ width: 320, height: 800 })
    await arriveAt(page, { gallery: TWELVE_LONG_CAPTIONS })

    expect((await frame(page).boundingBox())!.width).toBe(304)
    expect((await bar(page).boundingBox())!.height).toBe(20)
    expect((await caption(page).boundingBox())!.height).toBeLessThan(20)
    await expectNoOverflow(panel(page))
  })

  /** Retient les images : ce que le cadre réserve ne doit rien leur devoir. */
  const holdImages = (page: Page) => holdRequests(page, `${FILES_ORIGIN}/images/**`)

  test('le cadre réserve son carré avant toute image, quel que soit le format déclaré', async ({
    page,
  }) => {
    const image = buildImage('fiche', 'Une bannière')
    const banner = {
      ...image,
      height: image.width / 3,
      variants: image.variants.map((variant) => ({ ...variant, height: variant.width / 3 })),
    }
    await holdImages(page)
    await arriveAt(page, { gallery: [banner] })
    const { width, height } = (await frame(page).boundingBox())!

    expect(height).toBe(width)
    expect(width).toBeGreaterThan(0)
  })

  test('sur téléphone, une arrivée sur une ancre défile juste, et l’image arrivée n’y change rien', async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, 'tout défile sur téléphone seulement')
    const release = await holdImages(page)
    await arriveAt(
      page,
      {
        gallery: THREE_IMAGES,
        sections: [{ title: 'Fin', anchor: 'fin', body: LONG_DESCRIPTION }],
      },
      '#s-fin',
    )
    const sectionTop = async () =>
      Math.round((await panel(page).locator('[id="s-fin"]').boundingBox())!.y)

    await expect.poll(sectionTop).toBe(8)

    release()

    await expect
      .poll(() => gallery(page).getByRole('img').evaluate((image: HTMLImageElement) => image.complete))
      .toBe(true)
    expect(await sectionTop()).toBe(8)
  })

  test('sur téléphone, les rangées ne s’étirent pas sur une fiche courte', async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, 'une rangée au bureau')
    await arriveAt(page, { gallery: THREE_IMAGES, description: 'Court.' })

    expect((await gallery(page).boundingBox())!.height).toBe(412)
    expect((await page.locator('.project-reading').boundingBox())!.y).toBe(432)
  })

  test('sizes suit --photo : à 1024 × 768, la variante de 480 px suffit', async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile, 'densité de 2,75 : la plus grande variante, à toute largeur')
    await page.setViewportSize({ width: 1024, height: 768 })
    await arriveAt(page, { gallery: THREE_IMAGES })

    await expect
      .poll(() => gallery(page).getByRole('img').evaluate((image: HTMLImageElement) => image.currentSrc))
      .toMatch(/\/480\.webp$/)
  })

  test('sizes reprend mot pour mot la formule de --photo', async ({ page }) => {
    await arriveAt(page, { gallery: THREE_IMAGES })
    const photo = await panel(page).evaluate((element) =>
      getComputedStyle(element).getPropertyValue('--photo'),
    )

    expect(await gallery(page).getByRole('img').getAttribute('sizes')).toContain(`) ${photo},`)
  })
})

test.describe('d’une fiche à l’autre', () => {
  const OTHER = {
    slug: 'autre',
    title: 'Autre',
    gallery: [COVER, ...CAPTIONS.slice(0, 2).map((text) => buildImage('autre', text))],
  }

  test('une autre fiche ouverte pendant le fondu de sortie d’une arrivée directe repart de la première image', async ({
    page,
  }) => {
    await serveProjects(page, [ficheProject({ gallery: THREE_IMAGES }), ficheProject(OTHER)])
    await page.goto('/projets/fiche')
    await expect(panel(page)).toBeVisible()
    await nextImage(page).click()
    await nextImage(page).click()
    await expectImage(page, 2)
    await freezeAnimations(page)

    await page.keyboard.press('Escape')
    await expect(panel(page)).toHaveAttribute('data-state', 'closed')
    await page.locator('.card', { hasText: 'Autre' }).evaluate((card: HTMLElement) => card.click())

    await expect(panel(page)).toHaveAccessibleName('Autre')
    await expectImage(page, 0, 2)
  })
})

test.describe('une vidéo (#291)', () => {
  test('avant le clic de lecture, ni la vidéo ni ses sous-titres ne sont demandés : son aperçu seul', async ({
    page,
  }) => {
    const requested: string[] = []
    page.on('request', (request) => requested.push(new URL(request.url()).pathname))
    await arriveAt(page, { gallery: VIDEO_FIRST })
    const preview = gallery(page).getByRole('img', { name: VIDEO_CAPTION })
    await expect.poll(() => preview.evaluate((image: HTMLImageElement) => image.complete)).toBe(true)

    expect(requested.filter((path) => path.startsWith('/videos/'))).toEqual([])
    await expect(page.locator('video')).toHaveCount(0)

    // Le témoin : le clic, lui, la demande.
    await playButton(page).click()
    await expect.poll(() => requested).toContain('/videos/fiche/video.webm')
  })

  test('le clic lance la vidéo dans le cadre, entière, nommée par sa légende, le focus sur elle', async ({
    page,
  }) => {
    await arriveAt(page, { gallery: VIDEO_FIRST })

    await launchVideo(page)

    const video = galleryVideo(page)
    await expect(playButton(page)).toHaveCount(0)
    await expect(video).toHaveAccessibleName(VIDEO_CAPTION)
    await expect(video).toHaveCSS('object-fit', 'contain')
    await expect(video).toBeFocused()
    expect(await video.boundingBox()).toEqual(await frame(page).boundingBox())
    expect((await playState(video)).paused).toBe(false)
    // Le bouton de plein écran de ses commandes reste : son seul plein écran (#322).
    await expect(video).not.toHaveAttribute('controlslist')
  })

  test('ses sous-titres sont une piste « captions » en français, proposée sans être affichée', async ({
    page,
  }) => {
    await arriveAt(page, { gallery: VIDEO_FIRST })
    await launchVideo(page)

    const track = await galleryVideo(page).evaluate(({ textTracks }: HTMLVideoElement) => {
      const { kind, language, label, mode } = textTracks[0]
      return { count: textTracks.length, kind, language, label, mode }
    })
    expect(track).toEqual({
      count: 1,
      kind: 'captions',
      language: 'fr',
      label: 'Français',
      mode: 'disabled',
    })
  })

  test('un clic sur l’aperçu, hors du bouton, la lance aussi, sans ouvrir le plein écran ; le bouton reste le seul arrêt du clavier', async ({
    page,
  }) => {
    await arriveAt(page, { gallery: VIDEO_FIRST })
    const item = gallery(page).locator('.project-gallery-video').first()
    await expect(item.locator('button, [tabindex]')).toHaveCount(1)
    const { x, y } = (await frame(page).boundingBox())!

    // Le coin haut gauche de l'aperçu : loin du bouton, des flèches et de « Fermer la fiche ».
    await page.mouse.click(x + 60, y + 60)

    await expect.poll(async () => (await playState(galleryVideo(page))).paused).toBe(false)
    await expect(viewer(page)).toHaveCount(0)
  })

  for (const [state, prepare] of [
    ['son aperçu', async () => {}],
    ['lancée', launchVideo],
  ] as const) {
    test(`sur une vidéo, ${state}, « Agrandir l’image » n’existe pas ; il revient sur l’image voisine`, async ({
      page,
    }) => {
      await arriveAt(page, { gallery: VIDEO_FIRST })

      await prepare(page)

      await expect(expandButton(page)).toHaveCount(0)
      await nextByKey(page)
      await expect(expandButton(page)).toBeVisible()
    })
  }

  test('un clic sur la vidéo ne l’ouvre pas en plein écran', async ({ page }) => {
    await arriveAt(page, { gallery: VIDEO_FIRST })
    await launchVideo(page)

    await galleryVideo(page).click()

    await expect(viewer(page)).toHaveCount(0)
  })

  /**
   * Des trois voies qui changent d'élément — les flèches, ← et →, le balayage —, une vidéo qui joue
   * ne se quitte que par le clavier : sa lecture retire les flèches (#322, plus bas), et lancée,
   * elle ne se balaie plus (« au doigt », plus bas).
   */
  test('quittée par → au clavier, hors d’elle, la vidéo est en pause sans être rembobinée ; on la retrouve à son instant', async ({
    page,
  }) => {
    await arriveAt(page, { gallery: VIDEO_FIRST })
    await launchVideo(page)

    await nextByKey(page)
    await expect(caption(page)).toHaveText(CAPTIONS[0])

    // En pause dans la seconde, bien avant sa fin, près de 4 s : la pause vient du changement
    // d'élément.
    const video = galleryVideo(page)
    await expect.poll(async () => (await playState(video)).paused, { timeout: 1000 }).toBe(true)
    const left = await playState(video)
    expect(left.time).toBeGreaterThan(0.5)
    expect(left.time).toBeLessThan(3)

    await previousImage(page).click()
    await expect(caption(page)).toHaveText(VIDEO_CAPTION)
    // Rien ne la relance : un temps plus tard, elle n'a pas bougé.
    await page.waitForTimeout(500)
    expect(await playState(video)).toEqual(left)
  })

  test('images et vidéos défilent dans l’ordre de l’admin, et le compteur les compte', async ({
    page,
  }) => {
    await arriveAt(page, {
      gallery: [
        COVER,
        buildImage('fiche', CAPTIONS[0]),
        buildVideo('fiche', VIDEO_CAPTION),
        buildImage('fiche', CAPTIONS[1]),
      ],
    })

    for (const [text, count, video] of [
      [CAPTIONS[0], '1 / 3', 0],
      [VIDEO_CAPTION, '2 / 3', 1],
      [CAPTIONS[1], '3 / 3', 0],
      [CAPTIONS[0], '1 / 3', 0],
    ] as const) {
      await expect(gallery(page).getByRole('img')).toHaveAccessibleName(text)
      await expect(caption(page)).toHaveText(text)
      await expect(counter(page)).toHaveText(count)
      await expect(playButton(page)).toHaveCount(video)
      await nextImage(page).click()
    }
  })

  test('de l’arrivée à la fermeture du plein écran, aucune requête hors du site, de l’API et de l’hôte des médias', async ({
    page,
    baseURL,
  }) => {
    const origins = new Set<string>()
    page.on('request', (request) => origins.add(new URL(request.url()).origin))

    await arriveAt(page, { gallery: VIDEO_FIRST })
    await launchVideo(page)
    await nextByKey(page)
    await openViewer(page)
    await page.keyboard.press('Escape')
    await expect(viewer(page)).toHaveCount(0)

    expect([...origins].sort()).toEqual([API_ORIGIN, new URL(baseURL!).origin, FILES_ORIGIN].sort())
  })

  test('← et → sur la vidéo qui a le focus restent à ses commandes : la galerie ne change pas d’élément', async ({
    page,
  }) => {
    await arriveAt(page, { gallery: VIDEO_FIRST })
    await launchVideo(page)
    await expect(galleryVideo(page)).toBeFocused()

    // Chaque touche vérifiée seule : à deux éléments, la seconde ramènerait la première.
    for (const key of ['ArrowRight', 'ArrowLeft']) {
      await page.keyboard.press(key)
      await expect(caption(page)).toHaveText(VIDEO_CAPTION)
      await expect(counter(page)).toHaveText('1 / 2')
    }
  })

  test.describe('au doigt', () => {
    test.use({ hasTouch: true })

    test('l’aperçu se balaie ; lancée, la vidéo non : sa barre de commandes se glisse', async ({
      page,
    }) => {
      await arriveAt(page, { gallery: VIDEO_FIRST })

      await touch(page, -60, 0, 'touchEnd')
      await expect(caption(page)).toHaveText(CAPTIONS[0])
      await touch(page, 60, 0, 'touchEnd')
      await expect(caption(page)).toHaveText(VIDEO_CAPTION)

      await launchVideo(page)
      await touch(page, -60, 0, 'touchEnd')
      await expect(caption(page)).toHaveText(VIDEO_CAPTION)
      await expect(counter(page)).toHaveText('1 / 2')
    })
  })

  test.describe('les flèches, tant que la vidéo montrée joue (#322)', () => {
    test.beforeEach(async ({ page }) => {
      await arriveAt(page, { gallery: VIDEO_FIRST })
      await launchVideo(page)
    })

    test('elles sont retirées, hors de la tabulation ; « Fermer la fiche » reste', async ({ page }) => {
      await expectNoArrows(page)
      await expect(closeButton(page)).toBeVisible()

      // De la vidéo, Tab sort du cadre sans s'arrêter sur elles.
      await expect(galleryVideo(page)).toBeFocused()
      await page.keyboard.press('Tab')
      await expect(frame(page).locator(':focus')).toHaveCount(0)
    })

    test('le pointeur qui passe sur le cadre ne les ramène pas', async ({ page }) => {
      const { x, y, width, height } = (await frame(page).boundingBox())!

      await page.mouse.move(x + 20, y + 20)
      await page.mouse.move(x + width / 2, y + height / 2, { steps: 4 })

      await expectNoArrows(page)
    })

    for (const [moment, stop] of [
      ['à la pause', (video: HTMLVideoElement) => video.pause()],
      [
        'à la fin',
        (video: HTMLVideoElement) => {
          video.currentTime = video.duration
        },
      ],
    ] as const) {
      test(`${moment}, elles reviennent`, async ({ page }) => {
        await galleryVideo(page).evaluate(stop)

        await expect(previousImage(page)).toBeVisible()
        await expect(nextImage(page)).toBeVisible()
      })
    }

    test('relancée hors de la page — touche multimédia, image incrustée —, elle prend le focus de la flèche qu’elle retire', async ({
      page,
    }) => {
      const video = galleryVideo(page)
      await video.evaluate((element: HTMLVideoElement) => element.pause())
      await nextImage(page).focus()

      await video.evaluate((element: HTMLVideoElement) => element.play())

      await expectNoArrows(page)
      await expect(video).toBeFocused()
    })

    test('la fiche fermée pendant la lecture : la pause qu’impose sa fermeture ne les ramène pas', async ({
      page,
    }) => {
      // Figée, la fiche reste dans son fondu de sortie, et la pause se guette avant le clic.
      await freezeAnimations(page)
      const pauses = await galleryVideo(page).evaluateHandle((video: HTMLVideoElement) => ({
        paused: new Promise((resolve) => video.addEventListener('pause', resolve, { once: true })),
      }))

      await closeButton(page).click()
      await pauses.evaluate(({ paused }) => paused)

      // Par leur classe, celle que lit la chorégraphie (§4.6), dans la fiche qui se ferme.
      await expect(panel(page)).toHaveAttribute('data-state', 'closed')
      await expect(page.locator('.project-gallery-arrow')).toHaveCount(0)
    })
  })
})
