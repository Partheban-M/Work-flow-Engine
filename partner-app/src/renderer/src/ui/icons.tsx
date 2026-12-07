import type { ReactNode } from 'react'
import {
  Armchair, AudioLines, BadgeCheck, Banknote, Bath, BrickWall, Brush, Building2, CalendarCheck, CalendarHeart, CircleHelp, CircleStop, Compass,
  CookingPot, DoorOpen, DraftingCompass, Ear, Fan, FileText, Gem, Grid3x3, Hammer, HandCoins, HandHelping, HardHat, Headset, Heart, HeartHandshake, House,
  Image, IndianRupee, Info, KeyRound, Landmark, LandPlot, Languages, Layers, Leaf, Lightbulb, Mail, MapPinned, MessageCircle, MessageSquareText, Mic,
  PaintRoller, Palette, PartyPopper, Phone, PiggyBank, Play, Search, Send, ShieldCheck, SlidersHorizontal, Sofa, Sparkles, Star, Store, Sun, Tent, Timer,
  Trash2, Truck, Type, Undo2, UserPlus, UserRound, Users, UtensilsCrossed, Wallet, Wind, Wrench, Zap, type LucideIcon
} from 'lucide-react'

/** Extra icons, from the Lucide set. Names here are what the screens and the art map use. */
const LUCIDE: Record<string, LucideIcon> = {
  armchair: Armchair, audio: AudioLines, badge: BadgeCheck, banknote: Banknote, bath: Bath, brick: BrickWall, brush: Brush, building: Building2,
  calendar_check: CalendarCheck, calendar_heart: CalendarHeart, help: CircleHelp, stop: CircleStop, compass: Compass, cooking: CookingPot, door: DoorOpen,
  drafting: DraftingCompass, ear: Ear, fan: Fan, file: FileText, gem: Gem, grid: Grid3x3, hammer: Hammer, hand_coins: HandCoins, hand: HandHelping,
  hardhat: HardHat, headset: Headset, heart: Heart, family: HeartHandshake, house: House, image: Image, rupee: IndianRupee, info: Info, key: KeyRound,
  landmark: Landmark, plot: LandPlot, languages: Languages, layers: Layers, leaf: Leaf, bulb: Lightbulb, mail: Mail, map: MapPinned, chat: MessageCircle,
  sms: MessageSquareText, mic: Mic, roller: PaintRoller, palette: Palette, party: PartyPopper, call: Phone, piggy: PiggyBank, play: Play, search: Search,
  send: Send, shield: ShieldCheck, filter: SlidersHorizontal, sofa: Sofa, sparkles: Sparkles, star: Star, shop: Store, sun: Sun, tent: Tent, timer: Timer,
  trash: Trash2, truck: Truck, text_size: Type, undo: Undo2, user_plus: UserPlus, person: UserRound, users: Users, food: UtensilsCrossed, wallet: Wallet,
  wind: Wind, wrench: Wrench, zap: Zap
}

const PATHS: Record<string, ReactNode> = {
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  home: <path d="M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z" />,
  road: <path d="M9 3L6 21M15 3l3 18M12 4v3M12 10.5v3M12 17v3" />,
  store: <path d="M4 9l1.5-5h13L20 9M4 9v10a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V9M4 9h16M9 20v-6h6v6" />,
  user: <path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20.5c1-3.5 4-5 7.5-5s6.5 1.5 7.5 5" />,
  bell: <path d="M6 16V11a6 6 0 1 1 12 0v5l1.5 2H4.5zM10 20.5a2 2 0 0 0 4 0" />,
  alert: <path d="M12 4l9 16H3zM12 10v4.5M12 17.2v.3" />,
  clock: <path d="M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5.5l3.5 2" />,
  calendar: <path d="M5 6h14a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1zM4 10.5h16M8 3.5v4M16 3.5v4" />,
  approval: <path d="M9 12.5l2.2 2.2L15.5 10M12 3l7 3v5.5c0 4.5-3 7.8-7 9.5-4-1.7-7-5-7-9.5V6z" />,
  payment: <path d="M7 5h10M7 9h10M7 9c5.5 0 5.5 5.5 0 5.5L14 20M10 5c3.5 0 4 4 0 4" />,
  document: <path d="M7 3h7l4 4v13a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM14 3v4h4M9 12.5h6M9 16h6" />,
  choice: <path d="M4 5h7v7H4zM13 5h7v7h-7zM4 14h7v6H4zM13 14h7v6h-7z" />,
  work: <path d="M14 5l5 5M4 20l1-4.5L15.5 5a2 2 0 0 1 3.5 3.5L8.5 19z" />,
  supply: <path d="M3 7h11v9H3zM14 10h4l3 3v3h-7zM7 18.5a1.5 1.5 0 1 0 0-.1M17 18.5a1.5 1.5 0 1 0 0-.1" />,
  inspection: <path d="M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13zM15.5 15.5L20 20M8 10.5l2 2 3.5-3.5" />,
  pin: <path d="M12 21s7-6.2 7-11a7 7 0 1 0-14 0c0 4.8 7 11 7 11zM12 12.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z" />,
  phone: <path d="M6 3h3l1.5 4.5-2 1.5a11 11 0 0 0 6.5 6.5l1.5-2L21 15v3a3 3 0 0 1-3 3C10 21 3 14 3 6a3 3 0 0 1 3-3z" />,
  close: <path d="M6 6l12 12M18 6L6 18" />,
  back: <path d="M14.5 5l-7 7 7 7" />,
  next: <path d="M9.5 5l7 7-7 7" />,
  plus: <path d="M12 5v14M5 12h14" />,
  edit: <path d="M4 20h4L19 9l-4-4L4 16zM13 7l4 4" />,
  people: <path d="M9 11.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c.8-3 3-4.5 6.5-4.5s5.7 1.5 6.5 4.5M16 4.5a3.5 3.5 0 0 1 0 7M18 15.5c2 .5 3.2 2 3.7 4.5" />,
  list: <path d="M8 6h12M8 12h12M8 18h12M4 6h.1M4 12h.1M4 18h.1" />,
  camera: <path d="M4 8h3l1.5-2.5h7L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1zM12 16.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z" />,
  refresh: <path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3M19.5 4v4h-4" />,
  spark: <path d="M12 3v5M12 16v5M3 12h5M16 12h5M6 6l3 3M15 15l3 3M18 6l-3 3M9 15l-3 3" />,
  blueprint: <path d="M4 5h16v14H4zM4 10h9v9M13 14h7M9 5v5" />
}

export function Icon({ name, size = 22 }: { name: string; size?: number }): ReactNode {
  const Extra = LUCIDE[name]
  if (Extra) return <Extra size={size} strokeWidth={2} aria-hidden="true" />
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {PATHS[name] ?? PATHS.list}
    </svg>
  )
}
