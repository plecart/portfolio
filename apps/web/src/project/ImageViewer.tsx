import { DialogClose, DialogContent, DialogPortal, DialogTitle } from '@radix-ui/react-dialog'
import { type KeyboardEvent, type Ref, useState } from 'react'
import { CloseIcon } from '../chrome/icons.tsx'
import { strings } from '../strings.ts'
import { PAPER_BUTTON, type shownImages } from './project.ts'
import { useGestures } from './useGestures.ts'
import { useZoomView } from './useZoomView.ts'
import { keyCommand } from './viewerKeys.ts'
import { MIN_SCALE, panBy, snapToFit, stepZoom, toggleZoom, zoomAt } from './zoom.ts'

/** Une image que montre la galerie : sa légende et ses sources. */
type Image = ReturnType<typeof shownImages>['images'][number]

type ViewerProps = {
  image: Image
  onClose: () => void
}

/**
 * La couche plein écran de la galerie (issue #243) : un dialogue imbriqué dans la fiche, à rendre
 * dans le `Dialog` qui la tient ouverte. Sans `DialogOverlay`, comme la fiche : son `RemoveScroll`
 * poserait un `<style>` que la CSP de production bloque. On y regarde une image et on la zoome ; on
 * change d'image dans la galerie (#322).
 *
 * @param image L'élément que montre la galerie. La couche ne s'ouvre que sur une image, une vidéo
 *   ayant le plein écran de ses commandes natives (#322) ; pendant son fondu de sortie, la galerie
 *   peut déjà montrer une vidéo, dont elle montre alors l'aperçu.
 * @param onClose La fermeture par un toucher du fond, hors de l'image ; Radix tient les autres.
 */
export function ImageViewer(props: ViewerProps) {
  return (
    <DialogPortal>
      <ViewerLayer {...props} />
    </DialogPortal>
  )
}

/**
 * Le contenu de la couche, monté le temps qu'elle est ouverte, fondus compris : son zoom repart de
 * ×1 à chaque ouverture. Radix lui pose la référence dont `DialogPortal` suit le fondu de sortie,
 * transmise au `DialogContent` : sans elle, la couche disparaîtrait sans fondu.
 *
 * Toute la fenêtre, sur la palette sombre (`data-scheme`, tokens.css), dans les deux modes : la
 * zone d'image, puis sa barre, qui porte la légende ; ni flèches ni compteur (#322), aucun bouton
 * de zoom (décision 8). L'image tient entière dans la zone à ×1, centrée. Son `transform` s'écrit
 * par le CSSOM, comme la piste de la galerie.
 *
 * Le zoom (`useZoomView`) se commande de deux voies. Les gestes de la zone (`useGestures`) : le
 * double clic ou le double tape bascule de ×1 à ×2 au point visé, et revient à ×1 ; le glisser
 * déplace l'image ; molette et pincement zooment au point visé, et s'achèvent à ×1 sous ×1,05
 * (`snapToFit`) ; un toucher du fond ferme la couche. Le clavier, tenu par la couche qui retient le
 * focus (décision 6), suit `keyCommand` : + et − zooment d'une unité, au palier entier suivant ou
 * précédent, au centre de la zone ; zoomé, ← → ↑ ↓ déplacent l'image. Le double clic et les touches
 * glissent ; l'image suit le reste sans retard. Une touche qui commande la couche rompt un double
 * toucher commencé (`forgetTap`). Échap et le bouton « Fermer l'image » la ferment seule aussi ; le
 * focus revient à « Agrandir l'image ». Ce bouton est à 8 px des bords, à 16 px sous 600 px : là
 * où est « Fermer la fiche », que la croix ne quitte pas en ouvrant la couche (#322).
 */
function ViewerLayer({ ref, image, onClose }: ViewerProps & { ref?: Ref<HTMLDivElement> }) {
  const [zone, setZone] = useState<HTMLDivElement | null>(null)
  const { caption, src, srcSet, width, height } = image
  const { shown, box, glide, change, hold } = useZoomView(zone, { width, height })
  const zoomed = shown.scale > MIN_SCALE

  const { listeners, forgetTap } = useGestures(zone, {
    onDrag: (delta) => change((view, stage) => panBy(view, delta, stage)),
    onZoom: (factor, point) =>
      change((view, stage) => zoomAt(view, view.scale * factor, point, stage)),
    onPinchStart: hold,
    onPinch: (factor, from, to) =>
      change((_, stage, held) => zoomAt(held, held.scale * factor, from, stage, to)),
    onZoomEnd: () => change(snapToFit),
    onDoubleTap: (point) => change((view, stage) => toggleZoom(view, point, stage), true),
    onBackgroundTap: onClose,
  })

  /** Une touche (`keyCommand`) : zoomer ou déplacer l'image, en glissant. */
  const onKeyDown = (event: KeyboardEvent) => {
    const command = keyCommand(event, zoomed)
    if (!command) return
    event.preventDefault()
    forgetTap()
    change(
      (view, stage) =>
        'pan' in command ? panBy(view, command.pan, stage) : stepZoom(view, command.zoom, stage),
      true,
    )
  }

  return (
    <DialogContent
      ref={ref}
      aria-modal="true"
      aria-describedby={undefined}
      data-scheme="dark"
      className="image-viewer"
      onKeyDown={onKeyDown}
    >
      <DialogTitle className="sr-only">{strings.imageViewer}</DialogTitle>
      {/* Sous 600 px, à la place même de « Fermer la fiche » (`ProjectDialog`, #322). */}
      <DialogClose
        aria-label={strings.closeImage}
        className={`absolute top-(--s-4) right-(--s-4) z-10 sm:top-(--s-2) sm:right-(--s-2) ${PAPER_BUTTON}`}
      >
        <CloseIcon />
      </DialogClose>
      <div
        ref={setZone}
        className="image-viewer-zone"
        data-zoomed={zoomed || undefined}
        {...listeners}
      >
        <img
          src={src}
          srcSet={srcSet}
          width={width}
          height={height}
          sizes="100vw"
          alt={caption}
          draggable={false}
          className="image-viewer-image"
          data-glide={glide || undefined}
          style={
            box
              ? { ...box, transform: `translate(${shown.x}px, ${shown.y}px) scale(${shown.scale})` }
              : undefined
          }
        />
      </div>
      <div className="image-viewer-bar">
        <span className="project-gallery-caption">{caption}</span>
      </div>
    </DialogContent>
  )
}
