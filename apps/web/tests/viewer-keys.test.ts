/**
 * Le clavier de la couche plein écran (issue #243, décision 6), en logique pure : chaque forme
 * d'une touche — une touche, ses modificateurs, le zoom de la couche — commande la couche ou reste
 * au navigateur. Les formes se recensent ici, produit de trois listes écrites à la main ; celles
 * qui commandent la couche s'écrivent une à une, toute autre forme reste au navigateur.
 */
import { expect, test } from 'vitest'
import { type KeyCommand, keyCommand } from '../src/project/viewerKeys.ts'

/** Les touches de la couche, et une autre, qui la représente. */
const KEYS = ['+', '-', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Enter']

/** Aucun modificateur, puis chacun seul. */
const MODIFIERS = ['', 'Shift', 'Control', 'Alt', 'Meta']

/** Le zoom de la couche : l'image entière, ou au-delà. */
const STATES = { '×1': false, zoomé: true }

type State = keyof typeof STATES

/** Une forme, telle que la table la nomme : « Shift +, zoomé », « ArrowLeft, ×1 ». */
type Form = { key: string; modifier: string; state: State }
const nameOf = ({ key, modifier, state }: Form) => `${modifier && `${modifier} `}${key}, ${state}`

const FORMS: Form[] = KEYS.flatMap((key) =>
  MODIFIERS.flatMap((modifier) =>
    (Object.keys(STATES) as State[]).map((state) => ({ key, modifier, state })),
  ),
)

/**
 * Les formes qui commandent la couche. + et − zooment d'une unité, avec ou sans Maj, à ×1 comme
 * zoomé ; zoomé, les flèches déplacent l'image de 100 px à l'opposé de leur sens. À ×1, aucune
 * flèche : la couche ne change pas d'image (#322).
 */
const COMMANDS = new Map<string, KeyCommand>([
  ['+, ×1', { zoom: 1 }],
  ['+, zoomé', { zoom: 1 }],
  ['Shift +, ×1', { zoom: 1 }],
  ['Shift +, zoomé', { zoom: 1 }],
  ['-, ×1', { zoom: -1 }],
  ['-, zoomé', { zoom: -1 }],
  ['Shift -, ×1', { zoom: -1 }],
  ['Shift -, zoomé', { zoom: -1 }],
  ['ArrowLeft, zoomé', { pan: { x: 100, y: 0 } }],
  ['ArrowRight, zoomé', { pan: { x: -100, y: 0 } }],
  ['ArrowUp, zoomé', { pan: { x: 0, y: 100 } }],
  ['ArrowDown, zoomé', { pan: { x: 0, y: -100 } }],
])

test('70 formes recensées, dont 12 commandent la couche, chacune une forme recensée', () => {
  const names = FORMS.map(nameOf)

  expect(names).toHaveLength(70)
  expect(COMMANDS.size).toBe(12)
  expect([...COMMANDS.keys()].filter((name) => !names.includes(name))).toEqual([])
})

test.each(FORMS.map((form) => [nameOf(form), form] as const))('%s', (name, form) => {
  const { key, modifier, state } = form
  const pressed = {
    key,
    shiftKey: modifier === 'Shift',
    ctrlKey: modifier === 'Control',
    altKey: modifier === 'Alt',
    metaKey: modifier === 'Meta',
  }

  expect(keyCommand(pressed, STATES[state])).toEqual(COMMANDS.get(name))
})
