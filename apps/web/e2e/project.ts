/** La fiche et ses gestes, partagés par les scénarios. */
import { AxeBuilder } from '@axe-core/playwright'
import type { Locator, Page } from '@playwright/test'
import type { Point } from '../src/project/zoom.ts'
import { expect, serveProjects } from './api.ts'
import { settle } from './css.ts'
import { buildImage, buildProject, buildVideo, type Project } from './projects.ts'
import { cards, openTable } from './table.ts'

/** Le panneau de la fiche. */
export const panel = (page: Page) => page.getByRole('dialog')

/** Le bouton « Fermer la fiche ». */
export const closeButton = (page: Page) => page.getByRole('button', { name: 'Fermer la fiche' })

/** Le clic hors du panneau, au coin de la fenêtre : une fermeture dès 600 px seulement (spec §3.2). */
export const OUTSIDE = 'un clic hors du panneau'

/** Sous 600 px, le panneau est la fenêtre (spec §3.2) : rien n'est hors de lui. */
export const NO_OUTSIDE = 'sous 600 px, le panneau est la fenêtre'

/** Les quatre fermetures (spec §3.2), dont `OUTSIDE`, dès 600 px. */
export const CLOSINGS: [string, (page: Page) => Promise<unknown>][] = [
  ['le bouton', (page) => closeButton(page).click()],
  ['Échap', (page) => page.keyboard.press('Escape')],
  ['le retour du navigateur', (page) => page.goBack()],
  [OUTSIDE, (page) => page.mouse.click(4, 4)],
]

/** L'appui d'un clic à la main, en millisecondes : la page a le temps de réagir avant le relâché. */
const PRESS = 100

/**
 * Clique hors du panneau, sous sa marge basse, sur une carte de la table : le clic tomberait sur
 * elle s'il traversait.
 */
export async function clickOutsideOverCard(page: Page) {
  const { x, y } = await page.evaluate(() => {
    const { bottom } = document.querySelector('[role="dialog"]')!.getBoundingClientRect()
    const y = (bottom + innerHeight) / 2
    const card = [...document.querySelectorAll('.card')]
      .map((cell) => cell.getBoundingClientRect())
      .find((box) => box.top < y && y < box.bottom)!
    return { x: card.left + card.width / 2, y }
  })
  await page.mouse.click(x, y, { delay: PRESS })
}

/** La colonne de lecture, arrêt de tabulation de ce qui défile. */
export const readingColumn = (page: Page) => page.getByRole('region', { name: 'Contenu de la fiche' })

/** La galerie de la fiche, et ses deux flèches. */
export const gallery = (page: Page) => page.getByRole('group', { name: 'Images du projet' })
export const previousImage = (page: Page) => page.getByRole('button', { name: 'Image précédente' })
export const nextImage = (page: Page) => page.getByRole('button', { name: 'Image suivante' })

/**
 * La couverture des fiches des scénarios : la galerie ne la montre pas dès qu'une autre image est
 * prête (spec §4.4).
 */
export const COVER = buildImage('fiche', 'Couverture')

/**
 * Les légendes des trois images que montre la fiche des scénarios de galerie, et sa galerie : la
 * couverture, puis ces trois images.
 */
export const CAPTIONS = ['Écran d’accueil', 'Détail de l’interface', 'Vue d’ensemble']
export const THREE_IMAGES = [COVER, ...CAPTIONS.map((caption) => buildImage('fiche', caption))]

/**
 * La galerie d'une fiche qui montre deux images, flèches et compteur : la couverture, puis elles.
 */
export const TWO_IMAGES = [COVER, ...['Une', 'Deux'].map((caption) => buildImage('fiche', caption))]

/** La légende de la vidéo des scénarios (#291), et sa galerie : la couverture, elle, puis une image. */
export const VIDEO_CAPTION = 'Démo de l’admin'
export const VIDEO_FIRST = [COVER, buildVideo('fiche', VIDEO_CAPTION), buildImage('fiche', CAPTIONS[0])]

/** « Lire la vidéo », dans la galerie, ou dans `within` : la couche. */
export const playButton = (page: Page, within = gallery) =>
  within(page).getByRole('button', { name: 'Lire la vidéo' })

/** La vidéo lancée de la galerie. */
export const galleryVideo = (page: Page) => gallery(page).locator('video')

/** L'instant d'une vidéo, et si elle est en pause. */
export const playState = (video: Locator) =>
  video.evaluate(({ currentTime, paused }: HTMLVideoElement) => ({ time: currentTime, paused }))

/** Lance la vidéo de la galerie, et attend qu'elle ait joué au moins `seconds` secondes. */
export async function launchVideo(page: Page, seconds = 0.5) {
  await playButton(page).click()
  await expect.poll(async () => (await playState(galleryVideo(page))).time).toBeGreaterThan(seconds)
}

/** Le centre d'un élément. */
export async function center(element: Locator): Promise<Point> {
  const { x, y, width, height } = (await element.boundingBox())!
  return { x: x + width / 2, y: y + height / 2 }
}

/** « Agrandir l’image », le bouton de la galerie qui ouvre la couche plein écran (issue #243). */
export const expandButton = (page: Page) => page.getByRole('button', { name: 'Agrandir l’image' })

/** La couche plein écran, et son bouton de fermeture. */
export const viewer = (page: Page) => page.getByRole('dialog', { name: 'Image en plein écran' })
export const closeImageButton = (page: Page) => page.getByRole('button', { name: 'Fermer l’image' })

/** Un bouton de la couche, par son nom. */
export const viewerButton = (page: Page, name: string) => viewer(page).getByRole('button', { name })

/** L'image de la couche, et son compteur. */
export const viewerImage = (page: Page) => viewer(page).getByRole('img')
export const viewerCounter = (page: Page) => viewer(page).locator('.project-gallery-counter')

/** La boîte de la zone d'image de la couche : la fenêtre moins la barre. */
export const viewerZone = async (page: Page) =>
  (await page.locator('.image-viewer-zone').boundingBox())!

/**
 * Les bornes de la translation de la couche à ce facteur : le débord de l'image carrée des
 * scénarios, de chaque côté — à ×1, elle a pour côté le plus petit de la zone d'image.
 */
export async function boundsAt(page: Page, scale: number): Promise<Point> {
  const zone = await viewerZone(page)
  const side = Math.min(zone.width, zone.height)
  return {
    x: Math.max(0, (side * scale - zone.width) / 2),
    y: Math.max(0, (side * scale - zone.height) / 2),
  }
}

/** La transformation que la couche écrit sur son image : translation et facteur. */
export const transformOf = (page: Page) =>
  viewerImage(page).evaluate((image: HTMLElement) => image.style.transform)

/** La vue d'ouverture de la couche : l'image entière, centrée. */
export const FIT = 'translate(0px, 0px) scale(1)'

/**
 * Attend que la couche soit ouverte depuis plus d'un double toucher (500 ms, spec §4.4) : avant, un
 * toucher du fond est le second temps du double clic qui l'a ouverte, et ne la ferme pas.
 */
export const outlastOpening = (page: Page) => page.waitForTimeout(500)

/**
 * Un stylet glissé d'un point à un autre, en un pas : Playwright n'a que la souris, le clavier et un
 * écran tactile qui ne fait que toucher (doc de Playwright, classe `Touchscreen`, lue par context7 le
 * 2026-11-08) ; le protocole de Chromium simule le stylet.
 */
export async function penDrag(page: Page, from: Point, to: Point) {
  const client = await page.context().newCDPSession(page)
  const pen = (type: 'mouseMoved' | 'mousePressed' | 'mouseReleased', { x, y }: Point) =>
    client.send('Input.dispatchMouseEvent', {
      type,
      x,
      y,
      button: 'left',
      buttons: 1,
      clickCount: 1,
      pointerType: 'pen',
    })

  await pen('mouseMoved', from)
  await pen('mousePressed', from)
  await pen('mouseMoved', to)
  await pen('mouseReleased', to)
  await client.detach()
}

/**
 * Des doigts posés ensemble, menés chacun de son départ à son arrivée en quatre temps, puis levés —
 * ou interrompus par le navigateur (`touchCancel`).
 */
export async function fingers(
  page: Page,
  paths: [Point, Point][],
  end: 'touchEnd' | 'touchCancel' = 'touchEnd',
) {
  const client = await page.context().newCDPSession(page)
  const at = (step: number) =>
    paths.map(([from, to], id) => ({
      id,
      x: from.x + ((to.x - from.x) * step) / 4,
      y: from.y + ((to.y - from.y) * step) / 4,
    }))

  await client.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: at(0) })
  for (const step of [1, 2, 3, 4]) {
    await client.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: at(step) })
  }
  await client.send('Input.dispatchTouchEvent', { type: end, touchPoints: [] })
  await client.detach()
}

/** Deux touchers au même point, coup sur coup. */
export async function doubleTap(page: Page, { x, y }: Point) {
  await page.touchscreen.tap(x, y)
  await page.touchscreen.tap(x, y)
}

/** Ouvre la couche par « Agrandir l’image », fondu d'entrée achevé. */
export async function openViewer(page: Page) {
  await expandButton(page).click()
  await expect(viewer(page)).toBeVisible()
  await settle(page)
}

/** Le projet d'une fiche à un seul slug, ces champs remplacés. */
export const ficheProject = (overrides: Partial<Project> = {}) =>
  buildProject({ slug: 'fiche', title: 'Fiche', ...overrides })

/** Les deux liens d'une fiche. */
export const LINKS = {
  demo_url: 'https://demo.test/fiche',
  repository_url: 'https://depot.test/fiche',
}

/** De quoi faire défiler la colonne comme le panneau. */
export const LONG_DESCRIPTION = Array.from(
  { length: 40 },
  (_, index) => `Paragraphe ${index + 1} de la description.`,
).join('\n\n')

/** Arrive sur la fiche par son adresse. */
export async function arriveAt(page: Page, overrides: Partial<Project> = {}, hash = '') {
  await serveProjects(page, [ficheProject(overrides)])
  await page.goto(`/projets/fiche${hash}`)
  await expect(panel(page)).toBeVisible()
  await page.evaluate(async () => void (await document.fonts.ready))
  await settle(page)
}

/** Attend un élément sans débordement horizontal. */
export async function expectNoOverflow(element: Locator) {
  const { scrollWidth, clientWidth } = await element.evaluate(
    ({ scrollWidth, clientWidth }) => ({ scrollWidth, clientWidth }),
  )

  expect(scrollWidth).toBeLessThanOrEqual(clientWidth)
}

/**
 * Aucune violation d'axe sur ce qui est rendu.
 *
 * @param disabled Les règles écartées, chacune pour le motif que le scénario écrit.
 */
export async function expectNoViolations(page: Page, disabled: string[] = []) {
  const { violations } = await new AxeBuilder({ page }).disableRules(disabled).analyze()

  expect(violations.map((violation) => violation.id)).toEqual([])
}

/** Ouvre la fiche d'une carte par Entrée, qui ouvre d'emblée sur les deux projets. */
export async function openProject(card: Locator) {
  await card.press('Enter')
  await expect(panel(card.page())).toBeVisible()
  await settle(card.page())
}

/** Ouvre une table sur ces projets, puis la fiche de sa première carte. */
export async function openFromTable(page: Page, projects: Project[]) {
  await openTable(page, projects)
  await openProject(cards(page).first())
}

/** Attend la fiche fermée, panneau retiré au bout de son fondu de sortie, et l'adresse à `/`. */
export async function expectClosed(page: Page) {
  await expect(panel(page)).toHaveCount(0)
  await expect(page).toHaveURL('/')
}

/**
 * Attend le panneau à ses repères (spec §3.2) : la fenêtre sous 600 px, sinon ceux de 1280 × 800.
 *
 * @param box La boîte mesurée : le panneau, ou ce qui en partage la boîte — le cadre de fiche
 *   (§5.1).
 */
export async function expectPanelBox(page: Page, box: Locator = panel(page)) {
  const viewport = page.viewportSize()!

  expect(await box.boundingBox()).toEqual(
    viewport.width < 600
      ? { x: 0, y: 0, ...viewport }
      : { x: 24, y: 79, width: 1232, height: 642 },
  )
}

/**
 * Fige les animations de la page, celles qui partiront comme celles en cours : un panneau qui se
 * ferme reste dans son fondu de sortie.
 *
 * @returns Le geste qui les relance à leur vitesse.
 */
export async function freezeAnimations(page: Page) {
  const client = await page.context().newCDPSession(page)
  await client.send('Animation.enable')
  await client.send('Animation.setPlaybackRate', { playbackRate: 0 })
  return () => client.send('Animation.setPlaybackRate', { playbackRate: 1 })
}

/**
 * Consigne les violations de CSP de la page, telles que Chromium les écrit en console.
 *
 * @returns Les messages, dans un tableau qui se remplit au fil du scénario.
 */
export function watchCspViolations(page: Page): string[] {
  const violations: string[] = []
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) violations.push(message.text())
  })
  return violations
}

/**
 * Consigne les animations CSS qui partent à partir de maintenant, sur toute la page.
 *
 * @returns De quoi lire celles parties : nom, durée et courbe.
 */
export async function watchAnimations(page: Page) {
  const runs = await page.evaluateHandle(() => {
    const seen: { name: string; duration: string; curve: string }[] = []
    addEventListener('animationstart', ({ target, animationName: name }) => {
      const { animationDuration: duration, animationTimingFunction: curve } = getComputedStyle(
        target as Element,
      )
      seen.push({ name, duration, curve })
    })
    return seen
  })
  return () => runs.jsonValue()
}

/**
 * Retient, sans les laisser agir, les clics que la page laisse au navigateur : un onglet ouvert
 * échapperait aux interceptions de la page. Un clic du bouton du milieu est un `auxclick`.
 *
 * @returns De quoi lire le nombre de clics que l'application n'a pas annulés.
 */
export async function holdNativeClicks(page: Page) {
  const clicks = await page.evaluateHandle(() => {
    const held = { count: 0 }
    for (const type of ['click', 'auxclick']) {
      addEventListener(type, (event) => {
        if (!event.defaultPrevented) held.count += 1
        event.preventDefault()
      })
    }
    return held
  })
  return async () => (await clicks.jsonValue()).count
}
