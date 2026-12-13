"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";

import { LowMarginFlag, SourceBadge, StatusChip } from "@/components/Chips";
import { api } from "@/lib/api";
import { estimateRupees, percent } from "@/lib/format";
import { addItemToPlanStore, normalizeCatalogEntry } from "@/lib/plan";
import { authToken, planStore, scanStore, shopStore } from "@/lib/session";

const WELCOME_MESSAGE = {
  id: "welcome",
  role: "assistant",
  content:
    "Namaste! Ask me about festival demand, prices, margins, or your shelf order. · नमस्ते! त्योहार की मांग, दाम, मार्जिन या अपने ऑर्डर के बारे में पूछें।",
  items: [],
  source: null,
};

function promptsForPath(pathname) {
  if (pathname?.startsWith("/order")) {
    return [
      "Check low margin items",
      "Verify total profit",
      "High-margin festival picks",
      "Ghee & oil rates",
    ];
  }
  if (pathname?.startsWith("/scan")) {
    return [
      "What is missing for festival?",
      "Check my shelf status",
      "Next festival picks",
      "Low margin items",
    ];
  }
  return [
    "Next festival picks",
    "Low margin items",
    "Check my shelf/order",
    "Ghee & oil rates",
  ];
}

function RadarChatIcon() {
  return (
    <svg
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      style={{ flex: "none" }}
    >
      <rect
        x="3"
        y="3"
        width="18"
        height="14"
        fill="#FFFAF0"
        stroke="#1B1B1B"
        strokeWidth="2.5"
      />
      <path d="M7 17V21L12 17" fill="#FFFAF0" />
      <path
        d="M7 17V21L12 17"
        stroke="#1B1B1B"
        strokeWidth="2.5"
        strokeLinejoin="miter"
      />
      <rect x="7" y="8" width="2.5" height="2.5" fill="#1B1B1B" />
      <rect x="11" y="8" width="2.5" height="2.5" fill="#1B1B1B" />
      <rect x="15" y="8" width="2.5" height="2.5" fill="#1B1B1B" />
    </svg>
  );
}

function SpinnerIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      className="spin"
      aria-hidden="true"
    >
      <rect x="3" y="3" width="18" height="18" stroke="#1B1B1B" strokeWidth="3" />
      <rect x="3" y="3" width="8" height="8" fill="#1B1B1B" />
    </svg>
  );
}

export default function ChatDrawer({ hasDock = false }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState("");
  const [lastPrompt, setLastPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [addedKeys, setAddedKeys] = useState({});
  const [messages, setMessages] = useState([WELCOME_MESSAGE]);

  const listEndRef = useRef(null);
  const inputRef = useRef(null);
  const quickPrompts = promptsForPath(pathname);

  const latestSource = (() => {
    for (let i = messages.length - 1; i >= 0; i -= 1) {
      if (messages[i].role === "assistant" && messages[i].source) {
        return messages[i].source;
      }
    }
    return null;
  })();

  useEffect(() => {
    const onOpenChat = () => setOpen(true);
    window.addEventListener("fsr:open-chat", onOpenChat);
    return () => window.removeEventListener("fsr:open-chat", onOpenChat);
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    listEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [open, messages, busy]);

  useEffect(() => {
    if (!open) return;
    const id = setTimeout(() => inputRef.current?.focus(), 40);
    return () => clearTimeout(id);
  }, [open]);

  async function sendPrompt(rawText) {
    const text = String(rawText || "").trim();
    if (!text || busy) return;
    setLastPrompt(text);

    const userMsg = {
      id: `u-${Date.now()}`,
      role: "user",
      content: text,
      items: [],
    };

    const historyPayload = messages
      .filter((msg) => msg.id !== "welcome" && String(msg.content || "").trim())
      .slice(-8)
      .map((msg) => ({
        role: msg.role,
        text: String(msg.content).trim().slice(0, 1000),
      }));

    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setError("");
    setBusy(true);

    try {
      const currentShop = shopStore.get();
      const currentScan = scanStore.get();
      const currentPlan = planStore.get();

      const scanPayload = Array.isArray(currentScan?.items)
        ? currentScan.items
            .filter((line) => line && line.matched !== false && line.item)
            .map((line) => ({
              item: String(line.item),
              qty: Math.max(0, Math.min(9999, Math.round(Number(line.qty) || 0))),
              catalog_id: line.catalog_id || null,
              catalog_name: line.catalog_name || null,
              category: line.category || null,
              confidence: Math.max(0, Math.min(1, Number(line.confidence) || 0)),
            }))
        : [];

      const orderPayload = Array.isArray(currentPlan?.order)
        ? currentPlan.order
            .filter((row) => row && row.item)
            .map((row) => ({
              item: String(row.item),
              catalog_id: row.catalog_id || null,
              category: row.category || null,
              qty: Math.max(0, Math.min(99999, Math.round(Number(row.qty) || 0))),
              buy: Math.max(0, Number(row.buy) || 0),
              sell: Math.max(0, Number(row.sell) || 0),
              have: row.have != null ? Math.max(0, Math.round(Number(row.have) || 0)) : null,
              target: row.target != null ? Math.max(0, Math.round(Number(row.target) || 0)) : null,
            }))
        : [];

      const res = await api.chat(
        {
          message: text.slice(0, 500),
          history: historyPayload,
          shop: currentShop?.name ? currentShop : null,
          scan: scanPayload,
          festival: currentPlan?.festival?.name || null,
          order: orderPayload,
        },
        authToken()
      );

      const replyText =
        res?.reply ||
        res?.message ||
        res?.answer ||
        res?.text ||
        "Here is what I found for your shop.";

      const rawCards = Array.isArray(res?.items)
        ? res.items
        : Array.isArray(res?.suggestions)
          ? res.suggestions
          : [];

      const normalizedCards = rawCards
        .map(normalizeCatalogEntry)
        .filter((card) => card.item);

      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: replyText,
          items: normalizedCards,
          source: res?.source || null,
        },
      ]);
    } catch (caught) {
      setError(caught?.message || "Could not reach StockRadar Helper right now.");
    } finally {
      setBusy(false);
    }
  }

  function handleSubmit(event) {
    event.preventDefault();
    sendPrompt(input);
  }

  function handleAddCard(card, cardKey) {
    addItemToPlanStore(card, 1);
    setAddedKeys((prev) => ({ ...prev, [cardKey]: (prev[cardKey] || 0) + 1 }));
  }

  function handleReset() {
    setMessages([WELCOME_MESSAGE]);
    setError("");
    setAddedKeys({});
    setLastPrompt("");
    inputRef.current?.focus();
  }

  return (
    <>
      {!open ? (
        <button
          type="button"
          className={`chat-fab${hasDock ? " has-dock" : ""}`}
          onClick={() => setOpen(true)}
          aria-label="Ask StockRadar Helper"
        >
          <RadarChatIcon />
          <span className="chat-fab-label">Ask · पूछें</span>
        </button>
      ) : null}

      {open ? (
        <>
          <div
            className="chat-scrim"
            onClick={() => setOpen(false)}
            aria-hidden="true"
          />
          <section
            className="chat-panel"
            role="dialog"
            aria-modal="false"
            aria-label="StockRadar Helper"
          >
            <header className="chat-header">
              <div className="stack" style={{ gap: 4, minWidth: 0 }}>
                <strong style={{ fontSize: 15, lineHeight: 1.15 }}>
                  StockRadar Helper · स्टॉक सलाह
                </strong>
                {latestSource ? (
                  <div>
                    <SourceBadge source={latestSource} label="by" />
                  </div>
                ) : null}
              </div>
              <div className="row" style={{ gap: 6 }}>
                {messages.length > 1 ? (
                  <button
                    type="button"
                    className="btn sm paper"
                    onClick={handleReset}
                    disabled={busy}
                    style={{ padding: "5px 9px", fontSize: 12 }}
                    title="Start a new chat"
                  >
                    Clear · नया
                  </button>
                ) : null}
                <button
                  type="button"
                  className="chat-close"
                  onClick={() => setOpen(false)}
                  aria-label="Close helper"
                >
                  ×
                </button>
              </div>
            </header>

            <div className="chat-prompts" role="group" aria-label="Quick prompts">
              {quickPrompts.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="chat-prompt-chip"
                  onClick={() => sendPrompt(prompt)}
                  disabled={busy}
                >
                  {prompt}
                </button>
              ))}
            </div>

            <div className="chat-messages">
              {messages.map((msg) => (
                <div
                  key={msg.id}
                  className={`chat-bubble snap-in ${msg.role === "user" ? "user" : "assistant"}`}
                >
                  <p style={{ whiteSpace: "pre-wrap" }}>{msg.content}</p>

                  {msg.items?.length ? (
                    <div className="stack" style={{ gap: 8, marginTop: 10 }}>
                      {msg.items.map((card, idx) => {
                        const cardKey = `${msg.id}-${card.catalog_id || card.item}-${idx}`;
                        const addedCount = addedKeys[cardKey] || 0;
                        return (
                          <div key={cardKey} className="chat-item-card">
                            <div className="row between wrap" style={{ gap: 6 }}>
                              <strong className="small">{card.item}</strong>
                              {card.status ? <StatusChip status={card.status} /> : null}
                            </div>

                            <div className="row wrap" style={{ gap: 6, marginTop: 6 }}>
                              <span className="chip ghost small">
                                {estimateRupees(card.buy, card.estimate)} buy
                              </span>
                              <span className="chip ghost small">
                                {estimateRupees(card.sell, card.estimate)} sell
                              </span>
                              <span className="chip ghost small">
                                {percent(card.margin_pct)}
                              </span>
                              <LowMarginFlag show={card.low_margin} />
                            </div>

                            <div style={{ marginTop: 8 }}>
                              <button
                                type="button"
                                className={addedCount > 0 ? "btn sm pista block" : "btn sm block"}
                                onClick={() => handleAddCard(card, cardKey)}
                              >
                                {addedCount > 0
                                  ? `Added ✓${addedCount > 1 ? ` (×${addedCount})` : ""}`
                                  : "+ Add to order · जोड़ें"}
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              ))}

              {busy ? (
                <div className="chat-bubble assistant">
                  <div className="row" style={{ gap: 8 }}>
                    <SpinnerIcon />
                    <span className="small muted">Thinking… · सोच रहे हैं…</span>
                  </div>
                </div>
              ) : null}

              {error ? (
                <div className="banner mirchi stack shake-err" style={{ gap: 8 }}>
                  <span>{error}</span>
                  {lastPrompt ? (
                    <div>
                      <button
                        type="button"
                        className="btn sm paper"
                        onClick={() => sendPrompt(lastPrompt)}
                        disabled={busy}
                      >
                        Retry · फिर कोशिश करें
                      </button>
                    </div>
                  ) : null}
                </div>
              ) : null}

              <div ref={listEndRef} />
            </div>

            <form className="chat-composer" onSubmit={handleSubmit}>
              <input
                ref={inputRef}
                type="text"
                className="input"
                value={input}
                onChange={(event) => setInput(event.target.value)}
                placeholder="Ask anything… · कुछ भी पूछें…"
                disabled={busy}
                aria-label="Message StockRadar Helper"
              />
              <button
                type="submit"
                className="btn sm"
                disabled={busy || !input.trim()}
              >
                Send
              </button>
            </form>
          </section>
        </>
      ) : null}
    </>
  );
}
