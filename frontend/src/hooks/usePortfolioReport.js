import { useBooksSummary } from './useBooksSummary.js'

// `valuedOpen` is the live feed's open count, used until the books summary has loaded.
export function usePortfolioReport(valuedOpen) {
  const booksSummary = useBooksSummary()
  const { portfolio } = booksSummary
  const headline = portfolio.reported
  const reportedByBook = new Map(booksSummary.books.map((book) => [book.id, book.reported]))

  return {
    booksSummary,
    portfolio,
    headline,
    currency: headline.currency,
    activeTrades: booksSummary.data == null ? valuedOpen : portfolio.activeTrades,
    withReported: (books) =>
      books.map((book) => ({ ...book, reported: reportedByBook.get(book.id) ?? null })),
  }
}
