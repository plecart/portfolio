import { type Ref, useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { components } from '../api/schema.ts'
import { PlayIcon } from '../chrome/icons.tsx'
import { strings } from '../strings.ts'
import type { imageSources } from '../table/cards.ts'
import { useClickWithoutSwipe } from './useSwipe.ts'

type Video = components['schemas']['VideoOut']

/** Une vidéo lancée : l'instant où la reprendre, et si elle y reprend en lecture. */
export type Playback = { time: number; playing: boolean }

/** Ce que la vidéo montrée dit d'elle-même à la fiche : son instant, et si elle joue. */
type VideoHandle = { playback: () => Playback }

/**
 * La lecture des vidéos d'une galerie (#291), tenue par la fiche et partagée par la galerie et sa
 * couche plein écran : chacune monte sa propre `<video>`, et l'instant passe de l'une à l'autre.
 * Seule la vidéo montrée — celle de la galerie, couche fermée ; celle de la couche, ouverte —
 * reçoit `shown`.
 *
 * @returns `playbacks`, les vidéos lancées, par leur rang ; `shown`, la référence que la vidéo
 *   montrée reçoit ; `launch`, qui lance une vidéo depuis son début ; `leave`, qui retient l'instant
 *   de la vidéo montrée avant qu'elle cède la place — en lecture si elle jouait et que la couche
 *   s'ouvre sur elle (`resume`), en pause sinon.
 */
export function useVideoPlaybacks() {
  const [playbacks, setPlaybacks] = useState<ReadonlyMap<number, Playback>>(new Map())
  const shown = useRef<VideoHandle>(null)
  const keep = (position: number, playback: Playback) =>
    setPlaybacks((current) => new Map(current).set(position, playback))

  return {
    playbacks,
    shown,
    launch: (position: number) => keep(position, { time: 0, playing: true }),
    leave(position: number, resume: boolean) {
      const playback = shown.current?.playback()
      if (playback) keep(position, { ...playback, playing: resume && playback.playing })
    },
  }
}

type GalleryVideoProps = {
  caption: string
  video: Video
  sources: NonNullable<ReturnType<typeof imageSources>>
  sizes: string
  playback: Playback | undefined
  live: boolean
  onLaunch: () => void
  inert?: boolean
  ref?: Ref<VideoHandle>
}

/**
 * Une vidéo de la galerie (#291), à la place d'une image, dans la galerie comme dans sa couche :
 * entière, jamais recadrée. Avant d'être lancée, son aperçu — une image servie comme les autres — et
 * « Lire la vidéo » : aucune `<video>`, donc aucun octet de vidéo. Le bouton, seul arrêt du clavier,
 * ou un clic sur l'aperçu qui n'est pas un balayage la lance. Lancée, la vidéo et ses commandes
 * natives, qui gardent ses clics et ses touches, sans plein écran natif là où le navigateur lit
 * `controlsList` : Chromium, où « Agrandir l'image » en est la seule voie ; ni Firefox ni Safari
 * (MDN browser-compat-data, `api.HTMLMediaElement.controlsList`, lu le 2026-12-01).
 *
 * @param caption La légende, nom accessible de l'aperçu et de la vidéo (spec §4.4).
 * @param sources Les sources de l'aperçu (`imageSources`), et `sizes` sa taille.
 * @param playback Son instant, et sa lecture ; `undefined` tant qu'elle n'est pas lancée.
 * @param live Elle est montrée : hors de la vue, elle est en pause.
 * @param onLaunch Son lancement, par « Lire la vidéo » ou d'un clic sur l'aperçu.
 * @param inert Hors du cadre : retirée de l'arbre d'accessibilité, comme une image, et inerte —
 *   son bouton et ses commandes ne prennent pas le focus.
 * @param ref Ce qu'elle dit de son instant à la fiche, une fois lancée.
 */
export function GalleryVideo({
  caption,
  video,
  sources,
  sizes,
  playback,
  live,
  onLaunch,
  inert = false,
  ref,
}: GalleryVideoProps) {
  // Lancée d'ici, la vidéo prend le focus du bouton qu'elle remplace, qui disparaît.
  const [launched, setLaunched] = useState(false)
  const launch = () => {
    setLaunched(true)
    onLaunch()
  }
  const launchOnClick = useClickWithoutSwipe(launch)

  return (
    <div className="project-gallery-video" aria-hidden={inert} inert={inert}>
      {playback ? (
        <Player
          caption={caption}
          video={video}
          playback={playback}
          live={live}
          launched={launched}
          ref={ref}
        />
      ) : (
        <>
          {/* eslint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions -- « Lire la vidéo » porte le geste au clavier */}
          <img
            {...sources}
            sizes={sizes}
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
            onClick={launch}
          >
            <PlayIcon />
          </button>
        </>
      )}
    </div>
  )
}

/**
 * La `<video>` d'une vidéo lancée, à l'instant retenu, et de nouveau quand il change. Elle ne joue
 * d'elle-même qu'à son montage : lancée, ou reprise dans la couche où elle jouait. Elle est en pause
 * dès qu'elle n'est plus montrée, et n'en repart jamais seule.
 *
 * @param launched Lancée d'ici : elle prend le focus du bouton qu'elle remplace.
 */
function Player({
  caption,
  video,
  playback,
  live,
  launched,
  ref,
}: Pick<GalleryVideoProps, 'caption' | 'video' | 'live' | 'ref'> & {
  playback: Playback
  launched: boolean
}) {
  const element = useRef<HTMLVideoElement>(null)
  const [autoPlay] = useState(live && playback.playing)

  useImperativeHandle(
    ref,
    () => ({
      playback: () => ({ time: element.current!.currentTime, playing: !element.current!.paused }),
    }),
    [],
  )

  useEffect(() => {
    element.current!.currentTime = playback.time
  }, [playback])

  useEffect(() => {
    if (!live) element.current!.pause()
  }, [live])

  useEffect(() => {
    if (launched) element.current!.focus()
  }, [launched])

  return (
    // eslint-disable-next-line jsx-a11y/media-has-caption -- sous-titres facultatifs (#291, décision 5) : la piste suit le fichier VTT
    <video
      ref={element}
      aria-label={caption}
      src={video.url}
      crossOrigin="anonymous"
      controls
      controlsList="nofullscreen"
      autoPlay={autoPlay}
      playsInline
    >
      {video.captions && (
        <track kind="captions" src={video.captions} srcLang="fr" label={strings.captionsTrack} />
      )}
    </video>
  )
}
