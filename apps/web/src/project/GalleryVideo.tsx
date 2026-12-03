import { useEffect, useRef, useState } from 'react'
import type { components } from '../api/schema.ts'
import { PlayIcon } from '../chrome/icons.tsx'
import { strings } from '../strings.ts'
import type { imageSources } from '../table/cards.ts'
import { GALLERY_SIZES } from './project.ts'
import { useClickWithoutSwipe } from './useSwipe.ts'

type Video = components['schemas']['VideoOut']

/**
 * Les vidéos lancées d'une galerie (#291), tenues par la fiche. Une vidéo lancée garde sa
 * `<video>`, et avec elle son instant, tant que la galerie est montée : la piste ne démonte aucun
 * de ses éléments, et la couche plein écran n'en monte aucune (#322).
 *
 * @returns `playbacks`, les rangs des vidéos lancées ; `launch`, qui lance la vidéo de ce rang.
 */
export function useVideoPlaybacks() {
  const [playbacks, setPlaybacks] = useState<ReadonlySet<number>>(new Set())
  return {
    playbacks,
    launch: (position: number) => setPlaybacks((current) => new Set(current).add(position)),
  }
}

type GalleryVideoProps = {
  caption: string
  video: Video
  sources: NonNullable<ReturnType<typeof imageSources>>
  launched: boolean
  live: boolean
  onLaunch: () => void
  inert: boolean
}

/**
 * Une vidéo de la galerie (#291), à la place d'une image : entière, jamais recadrée. Avant d'être
 * lancée, son aperçu — une image servie comme les autres — et « Lire la vidéo » : aucune `<video>`,
 * donc aucun octet de vidéo. Le bouton, seul arrêt du clavier, ou un clic sur l'aperçu qui n'est
 * pas un balayage la lance. Lancée, la vidéo et ses commandes natives, qui gardent ses clics et
 * ses touches ; leur bouton de plein écran est son seul plein écran, dans tous les navigateurs
 * (#322).
 *
 * @param caption La légende, nom accessible de l'aperçu et de la vidéo (spec §4.4).
 * @param sources Les sources de l'aperçu (`imageSources`), servi à la taille de la galerie.
 * @param launched Elle est lancée : sa `<video>` remplace l'aperçu.
 * @param live Elle est montrée : hors de la vue, elle est en pause.
 * @param onLaunch Son lancement, par « Lire la vidéo » ou d'un clic sur l'aperçu.
 * @param inert Hors du cadre : retirée de l'arbre d'accessibilité, comme une image, et inerte —
 *   son bouton et ses commandes ne prennent pas le focus.
 */
export function GalleryVideo({
  caption,
  video,
  sources,
  launched,
  live,
  onLaunch,
  inert,
}: GalleryVideoProps) {
  const launchOnClick = useClickWithoutSwipe(onLaunch)

  return (
    <div className="project-gallery-video" aria-hidden={inert} inert={inert}>
      {launched ? (
        <Player caption={caption} video={video} live={live} />
      ) : (
        <>
          {/* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions -- « Lire la vidéo » porte le geste au clavier */}
          <img
            {...sources}
            sizes={GALLERY_SIZES}
            alt={caption}
            loading="lazy"
            draggable={false}
            onPointerDown={launchOnClick.onPointerDown}
            onClick={launchOnClick.onClick}
          />
          <button
            type="button"
            aria-label={strings.playVideo}
            className="project-gallery-play"
            onClick={onLaunch}
          >
            <PlayIcon />
          </button>
        </>
      )}
    </div>
  )
}

/**
 * La `<video>` d'une vidéo lancée, montée à son lancement : elle joue d'elle-même et prend le focus
 * du bouton qu'elle remplace, qui disparaît. Elle est en pause dès qu'elle n'est plus montrée, à
 * son instant, et n'en repart jamais seule.
 */
function Player({ caption, video, live }: Pick<GalleryVideoProps, 'caption' | 'video' | 'live'>) {
  const element = useRef<HTMLVideoElement>(null)

  useEffect(() => {
    if (!live) element.current!.pause()
  }, [live])

  useEffect(() => element.current!.focus(), [])

  return (
    // eslint-disable-next-line jsx-a11y/media-has-caption -- sous-titres facultatifs (#291, décision 5) : la piste suit le fichier VTT
    <video
      ref={element}
      aria-label={caption}
      src={video.url}
      crossOrigin="anonymous"
      controls
      autoPlay
      playsInline
    >
      {video.captions && (
        <track kind="captions" src={video.captions} srcLang="fr" label={strings.captionsTrack} />
      )}
    </video>
  )
}
