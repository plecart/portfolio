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
 *   (issue #243, décision 6), ou la fiche, fermée, revient à sa carte avec l'image choisie.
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
 * un balayage, dès qu'une image est prête : la couche, second dialogue imbriqué dans la fiche,
 * partage son rang et le lui laisse à la fermeture, où Radix rend le focus au bouton. Elle n'a pas
 * d'entrée d'historique : elle se ferme avec la fiche, au même rendu, et montre pendant son fondu de
 * sortie l'image choisie.
 *
 * Une vidéo (#291) prend la place d'une image (`GalleryVideo`) : un clic sur elle est à ses
 * commandes, il n'ouvre pas la couche ; lancée, elle ne se balaie plus, et « Agrandir l'image »
 * passe en haut à gauche du cadre (`data-launched`), sa barre de commandes libre. La galerie et la
 * couche montent chacune sa `<video>` ; la galerie tient leur lecture (`useVideoPlaybacks`). Tant
 * que la fiche est ouverte, chaque chemin qui retire la vidéo montrée de la vue retient d'abord son
 * instant (`leave`) : ouvrir ou fermer la couche (`view`), changer d'élément dans l'une ou dans
 * l'autre (`step`) — flèches, ← et →, balayage. Quittée, elle est en pause, à son instant. La
 * fiche qui se ferme ne retient rien : elle ferme la couche au rendu même, sans relève.
 *
 * Ouverte depuis sa carte, la photo de la carte s'y change en fondu en sa première image pendant le
 * vol ; sur le retour, elle garde l'image choisie, sur laquelle la photo réapparaît en fondu — sauf
 * quand son cadre ne montre que la couverture (`useChoreography`, spec §4.6).
 *
 * @param gallery Les images du projet, prêtes ou non.
 * @param open La fiche est ouverte ; fermée, elle ferme la couche avec elle.
 */
export function ProjectGallery({ gallery, open }: { gallery: Project['gallery']; open: boolean }) {
  const { images, coverOnly } = shownImages(gallery)
  const [viewing, setViewing] = useState(false)
  if (viewing && !open) setViewing(false)
  const { index, turn, navigable } = useImageIndex(images.length)
  const { playbacks, shown, launch, leave } = useVideoPlaybacks()
  const viewable = images.length > 0
  // L'élément montré est une vidéo lancée : ses commandes natives tiennent le bas du cadre.
  const launched = playbacks.has(index)

  /** Change d'élément, dans la galerie ou dans la couche, l'instant de la vidéo montrée retenu. */
  const step = (by: number) => {
    leave(index, false)
    turn(by)
  }
  useDirectionKeys(navigable && open && !viewing, step)
  const swipe = useSwipe(step)

  /** Ouvre ou ferme la couche, l'instant de la vidéo montrée retenu. */
  const view = (next: boolean) => {
    leave(index, next)
    setViewing(next)
  }
  const openOnClick = useClickWithoutSwipe(() => viewable && !images[index].video && view(true))

  /**
   * La vidéo de l'élément à ce rang, dans la galerie ou dans la couche.
   *
   * @param place `live`, elle est montrée : elle reçoit `shown`, et joue ; `sizes`, la taille de son
   *   aperçu ; `inert`, elle est hors du cadre.
   */
  const videoAt = (
    position: number,
    { live, sizes, inert }: { live: boolean; sizes: string; inert?: boolean },
  ) => {
    const { caption, video, ...sources } = images[position]
    return (
      video && (
        <GalleryVideo
          key={position}
          caption={caption}
          video={video}
          sources={sources}
          sizes={sizes}
          playback={playbacks.get(position)}
          live={live}
          onLaunch={() => launch(position)}
          inert={inert}
          ref={live ? shown : undefined}
        />
      )
    )
  }

  return (
    <Dialog open={viewing} onOpenChange={view}>
      <div role="group" aria-label={strings.projectImages} className="project-gallery">
        <div
          className="project-gallery-frame"
          data-cover={coverOnly || undefined}
          data-launched={launched || undefined}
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
                videoAt(position, {
                  live: open && !viewing && position === index,
                  sizes: GALLERY_SIZES,
                  inert: position !== index,
                })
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
          {navigable && <GalleryArrows onStep={step} />}
          {viewable && (
            <DialogTrigger aria-label={strings.expandImage} className="project-gallery-expand">
              <ExpandIcon />
            </DialogTrigger>
          )}
        </div>
        <div className="project-gallery-bar">
          <GalleryCaption caption={images[index]?.caption} index={index} count={images.length} />
        </div>
      </div>
      {viewable && (
        <ImageViewer
          images={images}
          index={index}
          onStep={step}
          onClose={() => view(false)}
          player={videoAt(index, { live: viewing, sizes: '100vw' })}
        />
      )}
    </Dialog>
  )
}
