import React from 'react'

export default function HoldingsPage({ portfolio, formatCash }) {
  const positions = Array.isArray(portfolio.positions) ? portfolio.positions : []

  const cash = Number(portfolio.cash_subunits || 0)
  const reserved = Number(portfolio.reserved_cash_subunits || 0)
  const available = cash - reserved

  return (
    <div className="page">
      <div className="card">
        <div className="card-header row space">
          <h3>Portfolio</h3>
          <span className="pill">Live</span>
        </div>
        <div className="row gap wrap">
          <div>Cash: <strong>${formatCash ? formatCash(cash) : cash}</strong></div>
          <div>Reserved: <strong>${formatCash ? formatCash(reserved) : reserved}</strong></div>
          <div>Available: <strong>${formatCash ? formatCash(available) : available}</strong></div>
        </div>
      </div>

      <div className="card">
        <div className="card-header"><h3>Holdings</h3></div>
        {positions.length === 0 ? (
          <div>No positions yet.</div>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Quantity</th>
                  <th>Reserved</th>
                </tr>
              </thead>
              <tbody>
                {positions.map((pos) => (
                  <tr key={pos.sym}>
                    <td>{pos.sym}</td>
                    <td>{pos.qty}</td>
                    <td>{pos.reserved_qty}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}
