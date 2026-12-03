import { Dialog, DialogTrigger } from '@radix-ui/react-dialog'
import { useEffect, useEffectEvent, useState } from 'react'
import type { Project } from '../api/projects.ts'
import { ExpandIcon } from '../chrome/icons.tsx'
import { strings } from '../strings.ts'
import { GalleryArrows } from './GalleryArrows.tsx'
import { GalleryCaption } from './GalleryCaption.tsx'
import { GalleryVideo, useVideoPlaybacks } from './GalleryVideo.tsx'
import { ImageViewer } from './ImageViewer.tsx'
import { directionStep, GALLERY_SIZES, hasModifier, isVideo, shownImages } from './project.ts'
import { useClickWithoutSwipe, useSwipe } from './useSwipe.ts'

/**
 * L'image montrée parmi `count`, en boucle dans les deux sens (spec §4.4).
 *
 * @param count Le nombre d'images.
 * @returns `index`, son rang ; `turn`, le pas qui la change ; `navigable`, plus d'une image à
 *   montrer.
 */
function useImageIndex(count: number) {
  const [index, setIndex] = useState(0)
  return {
    index,
    turn: (step: number) => setIndex((current) => (current + step + count) % count),
    navigable: count > 1,
  }
}

/**
 * ← et → de la galerie (spec §4.4) : ils la font avancer où que soit le focus dans le panneau, qui
 * le retient, d'où un écouteur global. Une touche modifiée reste au navigateur, une touche sur une
 * vidéo à ses commandes (`isVideo`).
 *
 * @param listening L'écouteur est posé ; suspendu, la couche plein écran tient seule les flèches
 *   (issue #243, décision 6), qui n'y changent pas d'image (#322), ou la fiche, fermée, revient à
 *   sa carte avec l'image choisie.
 * @param onStep Reçoit le pas de la touche.
 */
function useDirectionKeys(listening: boolean, onStep: (step: number) => void) {
  const followKey = useEffectEvent((event: KeyboardEvent) => {
    const step = directionStep(event.key)
    if (step === null || hasModifier(event) || isVideo(event.target)) return
    event.preventDefault()
    onStep(step)
  })

  useEffect(() => {
    if (!listening) return
    const listener = (event: KeyboardEvent) => followKey(event)
    addEventListener('keydown', listener)
    return () => removeEventListener('keydown', listener)
  }, [listening])
}

/**
 * La galerie d'une fiche (spec §4.4, §6.2) : une piste translatée dans un cadre carré, sa barre
 * dessous. Le carré et ses 20 px de barre se réservent en CSS : ni une image pas encore chargée, ni
 * une galerie sans image prête ne changent la hauteur du panneau (§3.2). Elle montre les images
 * prêtes sauf la couverture, ou la couverture seule (`shownImages`) ; son cadre le dit alors
 * (`data-cover`).
 *
 * Le `style` de la piste s'écrit par le CSSOM, que la CSP de production laisse passer. Les images
 * que la piste met hors du cadre sont retirées de l'arbre d'accessibilité.
 *
 * Son image s'ouvre en plein écran (issue #243) par « Agrandir l'image », ou d'un clic qui n'est pas
 * un balayage : la couche, second dialogue imbriqué dans la fiche, montre l'image de son rang sans
 * en changer (#322), et Radix rend le focus au bouton à sa fermeture. Elle n'a pas d'entrée
 * d'historique : elle se ferme avec la fiche, au même rendu, et montre pendant son fondu de sortie
 * l'image choisie.
 *
 * Une vidéo (#291) prend la place d'une image (`GalleryVideo`) : un clic sur elle est à ses
 * commandes, et « Agrandir l'image » n'existe pas sur elle — son plein écran est celui de ses
 * commandes natives (#322) ; lancée, elle ne se balaie plus. La galerie tient les vidéos lancées
 * (`useVideoPlaybacks`) : leur `<video>` reste montée d'un élément à l'autre, et une vidéo quittée
 * est en pause, à son instant. Tant que la vidéo montrée joue, les flèches se retirent, comme les
 * commandes d'un lecteur, et reviennent d'un coup à sa pause ou à sa fin, jamais au pointeur
 * (#322) ; ← et → changent toujours d'élément hors d'elle.
 *
 * Ouverte depuis sa carte, la photo de la carte s'y change en fondu en sa première image pendant le
 * vol ; sur le retour, elle garde l'image choisie, sur laquelle la photo réapparaît en fondu — sauf
 * quand son cadre ne montre que la couverture (`useChoreography`, spec §4.6).
 *
 * @param gallery Les images du projet, prêtes ou non.
 * @param open La fiche est ouverte ; fermée, elle ferme la couche avec elle, et ne suit plus les
 *   lectures de ses vidéos.
 */
export function ProjectGallery({ gallery, open }: { gallery: Project['gallery']; open: boolean }) {
  const { images, coverOnly } = shownImages(gallery)
  const [viewing, setViewing] = useState(false)
  if (viewing && !open) setViewing(false)
  const { index, turn, navigable } = useImageIndex(images.length)
  const { playbacks, playing, launch, follow } = useVideoPlaybacks()
  const viewable = images.length > 0
  // L'élément montré est une image : la couche l'agrandit.
  const expandable = viewable && !images[index].video
  // L'élément montré est une vidéo lancée : elle ne se balaie plus.
  const launched = playbacks.has(index)
  // Les flèches, sauf quand l'élément montré est la vidéo qui joue.
  const arrowsShown = navigable && playing !== index

  useDirectionKeys(navigable && open && !viewing, turn)
  const swipe = useSwipe(turn)
  const openOnClick = useClickWithoutSwipe(() => expandable && setViewing(true))

  return (
    <Dialog open={viewing} onOpenChange={setViewing}>
      <div role="group" aria-label={strings.projectImages} className="project-gallery">
        <div
          className="project-gallery-frame"
          data-cover={coverOnly || undefined}
          {...(navigable && !launched && swipe)}
        >
          {/* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- « Agrandir l'image » porte le geste au clavier */}
          <div
            className="project-gallery-track"
            style={{ translate: `${-index * 100}%` }}
            onPointerDown={openOnClick.onPointerDown}
            onClick={openOnClick.onClick}
          >
            {images.map(({ caption, video, ...sources }, position) =>
              video ? (
                <GalleryVideo
                  key={position}
                  caption={caption}
                  video={video}
                  sources={sources}
                  launched={playbacks.has(position)}
                  live={open && position === index}
                  onLaunch={() => launch(position)}
                  // Fermée, la fiche ne suit plus ses lectures : la pause qu'impose sa fermeture
                  // ne ramène pas les flèches pendant son retour (§4.6).
                  onPlaying={(plays) => open && follow(position, plays)}
                  inert={position !== index}
                />
              ) : (
                <img
                  key={position}
                  {...sources}
                  sizes={GALLERY_SIZES}
                  draggable={false}
                  alt={caption}
                  loading="lazy"
                  aria-hidden={position !== index}
                  className="project-gallery-image"
                />
              ),
            )}
          </div>
          {arrowsShown && <GalleryArrows onStep={turn} />}
          {expandable && (
            <DialogTrigger aria-label={strings.expandImage} className="project-gallery-expand">
              <ExpandIcon />
            </DialogTrigger>
          )}
        </div>
        <div className="project-gallery-bar">
          <GalleryCaption caption={images[index]?.caption} index={index} count={images.length} />
        </div>
      </div>
      {viewable && <ImageViewer image={images[index]} onClose={() => setViewing(false)} />}
    </Dialog>
  )
}
