import {
  Badge,
  Button,
  Codicon,
  EmptyState,
  GlyphSpinner,
  Input,
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  STATUSBAR_AREAS,
  atom,
  compactNumber,
  host,
  useI18n,
  usePluginI18n,
  useValue
} from '@hermes/plugin-sdk'
import { useEffect, useMemo, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const PLUGIN_ID = 'max-sessions-sidebar'
const BACKEND_PLUGIN_ID = 'max-platform'
const PLUGIN_NAME = 'MAX Messenger Sessions'
const PLUGIN_ROUTE = '/max-sessions'

// Plugin-scoped language packs. Desktop loads this entry as a standalone module;
// .desktop.yaml packs extend Core's catalog, not this plugin's private keys.
const messages = {
  en: {
    title: 'MAX Sessions',
    subtitle: 'Conversations and group chats from MAX messenger (max.ru)',
    refresh: 'Refresh',
    search: 'Search by topic or message...',
    loading: 'Loading conversations...',
    empty: 'No MAX sessions found',
    emptyDescription: 'No completed or active sessions from MAX users yet',
    searchEmpty: 'Try a different search query',
    loadError: error => `Could not load sessions: ${error}`,
    fetchFailed: 'Failed to fetch sessions',
    openError: error => `Could not open session: ${error}`,
    untitled: 'Untitled',
    tokenDetails: (input, output) => `Input: ${input}, Output: ${output}`,
    tokens: count => `${count} tok`,
    messageCount: 'Message count',
    messages: count => `${count} msgs`,
    open: 'Open MAX sessions',
    openCommand: 'MAX: Open Sessions List',
    toggleCommand: 'MAX: Toggle Statusbar Icon',
    statusbarOn: 'MAX statusbar icon enabled',
    statusbarOff: 'MAX statusbar icon disabled',
    rendererCdpTitle: 'Table rendering: Chromium/CDP active',
    rendererPillowTitle: 'Table rendering: Pillow fallback (Chromium not found)'
  },
  ru: {
    title: 'Сессии MAX',
    subtitle: 'Диалоги и групповые чаты мессенджера MAX (max.ru)',
    refresh: 'Обновить',
    search: 'Поиск по теме или сообщению...',
    loading: 'Загрузка диалогов...',
    empty: 'Сессии MAX не найдены',
    emptyDescription: 'Пока нет завершённых или активных сессий от пользователей MAX',
    searchEmpty: 'Попробуйте изменить поисковый запрос',
    loadError: error => `Ошибка загрузки: ${error}`,
    fetchFailed: 'Не удалось загрузить сессии',
    openError: error => `Не удалось открыть сессию: ${error}`,
    untitled: 'Без названия',
    tokenDetails: (input, output) => `Вход: ${input}, Выход: ${output}`,
    tokens: count => `${count} ток.`,
    messageCount: 'Количество сообщений',
    messages: count => `${count} сообщ.`,
    open: 'Открыть сессии MAX',
    openCommand: 'MAX: Открыть список сессий',
    toggleCommand: 'MAX: Переключить значок в статусбаре',
    statusbarOn: 'Иконка MAX включена в статусбаре',
    statusbarOff: 'Иконка MAX отключена в статусбаре',
    rendererCdpTitle: 'Рендер таблиц: активен Chromium/CDP',
    rendererPillowTitle: 'Рендер таблиц: резервный Pillow (Chromium не найден)'
  }
}

let pluginStorage = null
const statusbarVisible = atom(true)

function stored(key, fallback) {
  return pluginStorage ? pluginStorage.get(key, fallback) : fallback
}

function saveSetting(key, value) {
  if (pluginStorage) pluginStorage.set(key, value)
}

function toggleStatusbar(ctx) {
  const t = ctx.i18n.t
  const next = !statusbarVisible.get()
  statusbarVisible.set(next)
  saveSetting('showStatusbar', next)
  if (host.notify) {
    host.notify({
      kind: 'info',
      title: t('title'),
      message: t(next ? 'statusbarOn' : 'statusbarOff')
    })
  }
}

function MaxStatusbarChip() {
  const t = usePluginI18n(PLUGIN_ID)
  const visible = useValue(statusbarVisible)
  if (!visible) return null

  return jsxs('button', {
    type: 'button',
    title: t('open'),
    onClick: () => host.navigate(PLUGIN_ROUTE),
    style: {
      display: 'inline-flex',
      alignItems: 'center',
      gap: 5,
      height: '100%',
      padding: '0 8px',
      border: 0,
      background: 'transparent',
      color: 'var(--ui-text-secondary)',
      font: 'inherit',
      fontSize: '0.6875rem',
      cursor: 'pointer'
    },
    children: [
      jsx('img', {
        src: 'data:image/png;base64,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',
        alt: '',
        width: 16,
        height: 16,
        draggable: false,
        style: {
          display: 'block',
          width: 16,
          height: 16,
          borderRadius: 4,
          objectFit: 'cover'
        }
      }),
      jsx('span', { children: 'MAX' })
    ]
  })
}

// Respect the user's Desktop locale rather than pinning dates to Russian.
function dateTimeFormatters(locale) {
  let dateFormatter, timeFormatter
  try {
    dateFormatter = new Intl.DateTimeFormat(locale || 'en', {
      day: '2-digit', month: 'short', year: 'numeric'
    })
    timeFormatter = new Intl.DateTimeFormat(locale || 'en', {
      hour: '2-digit', minute: '2-digit'
    })
  } catch {
    return dateTimeFormatters('en')
  }
  return { dateFormatter, timeFormatter }
}

function formatDateTimeParts(ts, formatters) {
  if (!ts) return { date: '—', time: '' }
  try {
    const raw = typeof ts === 'number' && ts < 1e12 ? ts * 1000 : Number(ts)
    const d = new Date(raw)
    if (Number.isNaN(d.getTime())) return { date: '—', time: '' }
    return {
      date: formatters.dateFormatter.format(d),
      time: formatters.timeFormatter.format(d)
    }
  } catch {
    return { date: String(ts), time: '' }
  }
}

// Desktop routes `session.list` either to the legacy TUI handler (any limit,
// stored sessions by default) or to the session authority (`limit` 1..200,
// `scope` live/stored, extra keys rejected). 199 stays inside both contracts.
const SESSION_LIST_LIMIT = 199

function isInvalidParamsError(error) {
  if (!error) return false
  if ([4000, 4001, -32602].includes(error.code) || error.data?.reason === 'invalid_params') return true
  const data = typeof error.data === 'string' ? error.data : JSON.stringify(error.data ?? {})
  return /invalid[\s_-]*params/i.test(`${error.message ?? ''} ${data}`)
}

function mergeSessionRows(...groups) {
  const byId = new Map()
  for (const group of groups) {
    for (const row of Array.isArray(group) ? group : []) {
      if (!row || typeof row !== 'object') continue
      const id = String(row.id || row.session_id || '')
      if (!id) continue
      const previous = byId.get(id)
      byId.set(id, previous
        ? {
            ...previous,
            ...row,
            title: row.title || previous.title || '',
            preview: row.preview || previous.preview || '',
            started_at: row.started_at || previous.started_at || 0,
            running: row.running ?? previous.running
          }
        : row)
    }
  }
  return [...byId.values()].sort((a, b) => (Number(b.started_at) || 0) - (Number(a.started_at) || 0))
}

async function fetchAllSessionRows() {
  const base = { limit: SESSION_LIST_LIMIT }
  try {
    const stored = await host.request('session.list', { ...base, scope: 'stored' })
    let rows = Array.isArray(stored?.sessions) ? stored.sessions : []
    try {
      const live = await host.request('session.list', { ...base, scope: 'live' })
      rows = mergeSessionRows(rows, live?.sessions)
    } catch (error) {
      if (!isInvalidParamsError(error)) throw error
    }
    return rows
  } catch (error) {
    if (!isInvalidParamsError(error)) throw error
    // The legacy handler rejects the authority-only `scope` key; it already
    // returns stored and live rows, so one un-scoped call is the fallback.
    try {
      const res = await host.request('session.list', base)
      return Array.isArray(res?.sessions) ? res.sessions : []
    } catch (fallbackError) {
      if (!isInvalidParamsError(fallbackError)) throw fallbackError
      const res = await host.request('session.list', {})
      return Array.isArray(res?.sessions) ? res.sessions : []
    }
  }
}

async function fetchPluginStatus() {
  if (!host.request) return null
  try {
    const res = await host.request(`plugin.${BACKEND_PLUGIN_ID}.status`, {})
    return res && typeof res === 'object' ? res : null
  } catch {
    return null
  }
}

function MaxSessionsView() {
  const t = usePluginI18n(PLUGIN_ID)
  const { locale } = useI18n()
  const formatters = useMemo(() => dateTimeFormatters(locale), [locale])
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(false)
  const [sessions, setSessions] = useState([])
  const [error, setError] = useState(null)
  const [pluginStatus, setPluginStatus] = useState(null)

  const fetchSessions = async () => {
    setLoading(true)
    setError(null)
    try {
      const all = await fetchAllSessionRows()
      const maxList = all.filter(s => s && (s.source === 'max' || s.origin_platform === 'max'))
      setSessions(maxList)
    } catch (err) {
      console.error('[max-sessions] fetch error:', err)
      setError({ message: err?.message })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    fetchSessions()
    fetchPluginStatus().then(status => {
      if (status) setPluginStatus(status)
    })
    const unsub = host.onEvent ? host.onEvent('sessions.updated', () => fetchSessions()) : null
    return () => {
      if (typeof unsub === 'function') unsub()
    }
  }, [])

  const filtered = useMemo(() => {
    if (!search.trim()) return sessions
    const q = search.toLowerCase()
    return sessions.filter(s => {
      const title = (s.title || '').toLowerCase()
      const snippet = (s.snippet || s.preview || '').toLowerCase()
      return title.includes(q) || snippet.includes(q)
    })
  }, [sessions, search])

  const totalTokensAll = useMemo(() => {
    return sessions.reduce((acc, s) => {
      return acc + (s.input_tokens || 0) + (s.output_tokens || 0)
    }, 0)
  }, [sessions])

  const handleOpenSession = async (sessionId) => {
    try {
      await host.openSession(sessionId)
    } catch (e) {
      console.error('[max-sessions] open error:', e)
      if (host.notify) {
        host.notify({
          kind: 'error',
          title: t('title'),
          message: t('openError', e?.message || String(e))
        })
      }
    }
  }

  return jsxs('div', {
    className: 'flex h-full w-full flex-col bg-background text-foreground select-none overflow-hidden',
    children: [
      // Top Header Bar в нативном стиле Hermes
      jsxs('div', {
        className: 'flex shrink-0 items-center justify-between border-b border-border px-6 py-4 bg-card/40 backdrop-blur-sm',
        children: [
          jsxs('div', {
            className: 'flex items-center gap-3',
            children: [
              jsx('div', {
                className: 'flex size-9 items-center justify-center rounded-lg bg-primary/10 text-primary border border-primary/20',
                children: jsx(Codicon, { name: 'comment-discussion', className: 'text-lg' })
              }),
              jsxs('div', {
                className: 'flex flex-col',
                children: [
                  jsxs('div', {
                    className: 'flex items-center gap-2',
                    children: [
                      jsx('h1', {
                        className: 'text-base font-semibold tracking-tight text-foreground',
                        children: t('title')
                      }),
                      jsx(Badge, {
                        variant: 'secondary',
                        className: 'font-mono text-xs px-2 py-0.5 rounded-full',
                        children: String(sessions.length)
                      }),
                      pluginStatus?.transport ? jsx(Badge, {
                        variant: 'outline',
                        className: 'font-mono text-xs px-2 py-0.5 text-muted-foreground border-border/80',
                        children: String(pluginStatus.transport)
                      }) : null,
                      pluginStatus?.table_as_image && pluginStatus?.table_renderer && pluginStatus.table_renderer !== 'disabled' ? jsx(Badge, {
                        variant: 'outline',
                        title: t(pluginStatus.table_renderer === 'cdp' ? 'rendererCdpTitle' : 'rendererPillowTitle'),
                        className: 'font-mono text-xs px-2 py-0.5 text-muted-foreground border-border/80',
                        children: pluginStatus.table_renderer === 'cdp' ? 'CDP' : 'Pillow'
                      }) : null,
                      totalTokensAll > 0 ? jsx(Badge, {
                        variant: 'outline',
                        className: 'font-mono text-xs px-2 py-0.5 text-muted-foreground border-border/80',
                        children: t('tokens', compactNumber(totalTokensAll))
                      }) : null
                    ]
                  }),
                  jsxs('div', {
                    className: 'flex items-center gap-2 text-xs text-muted-foreground',
                    children: [
                      jsx('span', { children: t('subtitle') }),
                      jsx('span', { className: 'text-muted-foreground/40', children: '·' }),
                      jsx('a', {
                        href: 'https://github.com/Realmagnum/hermes-max-integration',
                        target: '_blank',
                        rel: 'noopener noreferrer',
                        className: 'text-primary/90 hover:text-primary hover:underline transition-colors',
                        children: 'GitHub ↗'
                      })
                    ]
                  })
                ]
              })
            ]
          }),
          jsxs('div', {
            className: 'flex items-center gap-2',
            children: [
              jsx(Button, {
                variant: 'outline',
                size: 'sm',
                disabled: loading,
                onClick: fetchSessions,
                className: 'h-8 px-3 text-xs gap-1.5 shadow-none border-border hover:bg-muted/60',
                children: jsxs('span', {
                  className: 'flex items-center gap-1.5',
                  children: [
                    loading ? jsx(GlyphSpinner, { className: 'size-3.5' }) : jsx(Codicon, { name: 'refresh', className: 'text-xs' }),
                    t('refresh')
                  ]
                })
              })
            ]
          })
        ]
      }),

      // Filter Toolbar
      jsx('div', {
        className: 'shrink-0 px-6 py-3 border-b border-border/60 bg-background/50',
        children: jsx('div', {
          className: 'relative max-w-md',
          children: jsxs('div', {
            className: 'relative flex items-center',
            children: [
              jsx(Codicon, {
                name: 'search',
                className: 'absolute left-2.5 text-muted-foreground/60 text-sm pointer-events-none'
              }),
              jsx(Input, {
                placeholder: t('search'),
                value: search,
                onChange: e => setSearch(e.target.value),
                style: { paddingLeft: 28 },
                className: 'h-8 pl-8 pr-3 text-xs bg-muted/30 border-border/80 focus-visible:ring-1 focus-visible:ring-primary rounded-md'
              })
            ]
          })
        })
      }),

      // Sessions List
      jsx('div', {
        className: 'flex-1 overflow-y-auto px-6 py-3',
        children: error
          ? jsx('div', {
              className: 'p-4 text-xs text-destructive bg-destructive/10 border border-destructive/20 rounded-md',
              children: t('loadError', error.message || t('fetchFailed'))
            })
          : filtered.length === 0
          ? jsx(EmptyState, {
              title: t(loading ? 'loading' : 'empty'),
              description: t(loading ? 'loading' : search ? 'searchEmpty' : 'emptyDescription')
            })
          : jsx('div', {
              className: 'divide-y divide-border/40 border border-border/60 rounded-lg overflow-hidden bg-card/20 shadow-xs',
              children: filtered.map(s => {
                const title = s.title?.trim() || t('untitled')
                const timestamp = s.last_active || s.last_activity_at || s.started_at
                const { date, time } = formatDateTimeParts(timestamp, formatters)
                const totalTokens = (s.input_tokens || 0) + (s.output_tokens || 0)
                const snippet = s.snippet || s.preview || null

                return jsxs('div', {
                  key: s.id,
                  onClick: () => handleOpenSession(s.id),
                  className: 'group flex items-center justify-between gap-3 px-3.5 py-2 hover:bg-muted/50 cursor-pointer transition-colors',
                  children: [
                    // Left: Icon + Title + Snippet + Profile
                    jsxs('div', {
                      className: 'flex items-center gap-2.5 min-w-0 flex-1',
                      children: [
                        jsx('div', {
                          className: 'flex size-6 shrink-0 items-center justify-center rounded-md bg-muted/50 text-muted-foreground group-hover:bg-primary/15 group-hover:text-primary transition-colors',
                          children: jsx(Codicon, { name: 'comment', className: 'text-xs' })
                        }),
                        jsxs('div', {
                          className: 'flex flex-col min-w-0 flex-1 gap-0.5',
                          children: [
                            jsxs('div', {
                              className: 'flex items-center gap-2 min-w-0',
                              children: [
                                jsx('span', {
                                  className: 'text-[13px] font-normal text-foreground/90 group-hover:text-foreground truncate transition-colors',
                                  children: title
                                }),
                                s.profile && s.profile !== 'default' ? jsx(Badge, {
                                  variant: 'outline',
                                  className: 'text-[11px] px-1.5 py-0 h-4 font-normal text-muted-foreground group-hover:text-foreground transition-colors',
                                  children: s.profile
                                }) : null
                              ]
                            }),
                            snippet ? jsx('p', {
                              className: 'text-xs text-muted-foreground/80 group-hover:text-foreground/90 line-clamp-1 break-all leading-snug transition-colors',
                              children: snippet
                            }) : null
                          ]
                        })
                      ]
                    }),

                    // Right: Metrics (Tokens, Messages, inline Date + aligned Time)
                    jsxs('div', {
                      className: 'flex shrink-0 items-center gap-4 text-right tabular-nums text-xs',
                      children: [
                        // Tokens & Messages group
                        jsxs('div', {
                          className: 'flex items-center gap-2.5',
                          children: [
                            totalTokens > 0 ? jsxs('div', {
                              className: 'flex items-center gap-1 text-xs text-muted-foreground group-hover:text-foreground bg-muted/40 px-2 py-0.5 rounded border border-border/40 transition-colors',
                              title: t('tokenDetails', s.input_tokens || 0, s.output_tokens || 0),
                              children: [
                                jsx(Codicon, { name: 'symbol-numeric', className: 'text-[11px] text-muted-foreground/70 group-hover:text-foreground transition-colors' }),
                                t('tokens', compactNumber(totalTokens))
                              ]
                            }) : null,
                            s.message_count ? jsxs('div', {
                              className: 'flex items-center gap-1 text-xs text-muted-foreground group-hover:text-foreground transition-colors whitespace-nowrap',
                              title: t('messageCount'),
                              children: [
                                jsx(Codicon, { name: 'mail', className: 'text-[11px] text-muted-foreground/70 group-hover:text-foreground transition-colors' }),
                                t('messages', s.message_count)
                              ]
                            }) : null
                          ]
                        }),

                        // Inline Date + aligned Time
                        jsxs('div', {
                          className: 'flex items-center justify-end gap-2 text-xs whitespace-nowrap',
                          children: [
                            jsx('span', {
                              className: 'text-muted-foreground group-hover:text-foreground transition-colors',
                              children: date
                            }),
                            time ? jsx('span', {
                              className: 'w-11 text-right text-muted-foreground/80 group-hover:text-foreground transition-colors',
                              children: time
                            }) : null
                          ]
                        }),

                        // Arrow action icon
                        jsx(Codicon, {
                          name: 'chevron-right',
                          className: 'text-muted-foreground/40 text-xs transition-all group-hover:translate-x-0.5 group-hover:text-foreground'
                        })
                      ]
                    })
                  ]
                })
              })
            })
      })
    ]
  })
}

function register(ctx) {
  ctx.i18n.register(messages)
  const t = ctx.i18n.t
  pluginStorage = ctx.storage || null
  statusbarVisible.set(!!stored('showStatusbar', true))

  ctx.register({
    id: 'page',
    area: ROUTES_AREA,
    data: { path: PLUGIN_ROUTE },
    render: () => jsx(MaxSessionsView, {})
  })

  ctx.register({
    id: 'nav',
    area: SIDEBAR_NAV_AREA,
    order: 35,
    data: {
      path: PLUGIN_ROUTE,
      label: 'MAX',
      codicon: 'comment-discussion'
    }
  })

  // Palette labels are static contributions: rebuild through the public SDK
  // when the user's locale changes. React views use the reactive scoped hook.
  let paletteDisposers = []
  const registerPalette = () => {
    paletteDisposers.forEach(dispose => dispose())
    paletteDisposers = [
      ctx.register({
        id: 'open',
        area: PALETTE_AREA,
        data: {
          id: `${PLUGIN_ID}.open`,
          label: t('openCommand'),
          keywords: ['max', 'messenger', 'sessions', 'chat', 'макс', 'сообщения'],
          run: () => host.navigate(PLUGIN_ROUTE)
        }
      }),
      ctx.register({
        id: 'toggle-statusbar',
        area: PALETTE_AREA,
        data: {
          id: `${PLUGIN_ID}.toggleStatusbar`,
          label: t('toggleCommand'),
          keywords: ['max', 'statusbar', 'icon', 'sessions', 'макс', 'статусбар', 'значок'],
          run: () => toggleStatusbar(ctx)
        }
      })
    ]
  }
  registerPalette()
  // Older supported SDKs lack the static-contribution subscription. Their
  // page, statusbar and notifications still follow the active locale; palette
  // labels refresh on plugin reload instead of crashing registration.
  if (typeof ctx.i18n.onLocaleChange === 'function') {
    ctx.i18n.onLocaleChange(registerPalette)
  }

  if (STATUSBAR_AREAS && STATUSBAR_AREAS.right) {
    ctx.register({
      id: 'statusbar',
      area: STATUSBAR_AREAS.right,
      order: 135,
      render: () => jsx(MaxStatusbarChip, {})
    })
  }
}

export default {
  id: PLUGIN_ID,
  name: PLUGIN_NAME,
  version: '1.1.0',
  description: 'Native Hermes-styled view and navigation for MAX messenger sessions',
  register
}
