/**
 * AI 回答的 markdown 渲染（全站共用）。
 *
 * 模型输出里可能夹带 HTML（日志文本、外部数据都可能进提示词），所以先把原文
 * 转义再交给 marked：只渲染 markdown 语法，不渲染任何 HTML 标签；链接也只放行
 * http(s)/mailto/站内锚点/站内路径。
 */
import { marked } from 'marked'

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

marked.use({
  gfm: true,
  breaks: true,
  renderer: {
    link({ href, title, tokens }) {
      const url = href || ''
      if (!/^(https?:|mailto:|#|\/)/i.test(url)) return escapeHtml(this.parser.parseInline(tokens))
      const label = this.parser.parseInline(tokens)
      const t = title ? ` title="${escapeHtml(title)}"` : ''
      return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer"${t}>${label}</a>`
    },
  },
})

export function renderAiMarkdown(text) {
  if (!text) return ''
  return marked.parse(escapeHtml(text))
}