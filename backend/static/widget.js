/*!
 * Matriabot Widget v1.0
 * Widget embebible como globo flotante o página completa
 * Uso: <script src="URL/static/widget.js"></script>
 *      window.Matriabot.init({ botId, apiUrl, primaryColor, position })
 */
(function(window) {
  'use strict';

  // ─── CSS ───────────────────────────────────────────────────
  const CSS = `
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap');

    #matriabot-container * { box-sizing: border-box; font-family: 'Inter', sans-serif; }

    /* Floating Button */
    #matriabot-trigger {
      position: fixed;
      width: 56px; height: 56px;
      border-radius: 50%;
      background: var(--rb-color, #6c63ff);
      border: none; cursor: pointer;
      padding: 0;  /* los temas del sitio anfitrión suelen dar padding a todo <button> y aplastan el ícono */
      box-shadow: 0 4px 20px rgba(0,0,0,0.25);
      display: flex; align-items: center; justify-content: center;
      font-size: 24px;
      z-index: 999998;
      transition: transform 0.2s, box-shadow 0.2s;
      animation: rbPulse 3s infinite;
    }
    #matriabot-trigger:hover { transform: scale(1.08); box-shadow: 0 6px 28px rgba(0,0,0,0.3); }
    @keyframes rbPulse {
      0%, 100% { box-shadow: 0 4px 20px rgba(0,0,0,0.25); }
      50% { box-shadow: 0 4px 28px var(--rb-color, #6c63ff), 0 0 0 8px rgba(108,99,255,0.12); }
    }
    #rb-trigger-icon {
      width: 100%; height: 100%; border-radius: 50%;
      display: flex; align-items: center; justify-content: center; overflow: hidden;
    }
    #matriabot-trigger.bottom-right { bottom: 24px; right: 24px; }
    #matriabot-trigger.bottom-left { bottom: 24px; left: 24px; }
    #matriabot-trigger.top-right { top: 24px; right: 24px; }

    /* Notification badge */
    #matriabot-badge {
      position: absolute; top: -4px; right: -4px;
      background: #ef4444; color: #fff;
      width: 18px; height: 18px; border-radius: 50%;
      font-size: 10px; font-weight: 700;
      display: none; align-items: center; justify-content: center;
    }

    /* Chat Window */
    #matriabot-window {
      position: fixed;
      /* ancla para #rb-help-menu (position: absolute) */
      width: 380px;
      height: 560px;
      background: #ffffff;
      border-radius: 16px;
      box-shadow: 0 20px 60px rgba(0,0,0,0.2);
      z-index: 999999;
      display: none;
      flex-direction: column;
      overflow: hidden;
      animation: rbSlideIn 0.25s cubic-bezier(0.34,1.56,0.64,1);
    }
    @keyframes rbSlideIn { from { opacity:0; transform: scale(0.85) translateY(20px); } }

    #matriabot-window.open { display: flex; }
    #matriabot-window.bottom-right { bottom: 92px; right: 24px; }
    #matriabot-window.bottom-left { bottom: 92px; left: 24px; }
    #matriabot-window.top-right { top: 92px; right: 24px; }

    /* Header */
    #rb-header {
      background: linear-gradient(135deg, var(--rb-color, #6c63ff), var(--rb-color2, #a78bfa));
      padding: 14px 16px;
      display: flex; align-items: center; gap: 10px;
      flex-shrink: 0;
    }
    #rb-gov-logo { height: 26px; width: auto; border-radius: 4px; flex-shrink: 0; }
    #rb-org-logo { height: 26px; width: auto; border-radius: 4px; flex-shrink: 0; }
    #rb-avatar {
      width: 36px; height: 36px; border-radius: 50%;
      background: rgba(255,255,255,0.25);
      display: flex; align-items: center; justify-content: center;
      font-size: 18px; flex-shrink: 0;
    }
    #rb-header-info { flex: 1; min-width: 0; }  /* min-width: 0 deja que el nombre se recorte con "…" en vez de partirse en dos líneas */
    #rb-bot-name { color: #fff; font-size: 14px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    #rb-status { font-size: 11px; color: rgba(255,255,255,0.75); display: flex; align-items: center; gap: 4px; }
    .rb-dot { width: 6px; height: 6px; border-radius: 50%; background: #4ade80; animation: rbBlink 2s infinite; }
    @keyframes rbBlink { 0%,100% { opacity:1; } 50% { opacity:0.4; } }
    #rb-close-btn {
      padding: 0;
      background: rgba(255,255,255,0.15); border: none; cursor: pointer;
      color: #fff; width: 28px; height: 28px; border-radius: 50%;
      font-size: 16px; display: flex; align-items: center; justify-content: center;
      transition: background 0.15s;
    }
    #rb-close-btn:hover { background: rgba(255,255,255,0.25); }
    #rb-help-btn {
      background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff;
      width: 28px; height: 28px; border-radius: 50%; font-size: 14px; flex-shrink: 0;
      display: flex; align-items: center; justify-content: center; transition: background 0.15s;
    }
    #rb-help-btn:hover { background: rgba(255,255,255,0.3); }
    #rb-help-menu {
      display: none; position: absolute; top: 66px; right: 12px; background: #fff;
      border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,0.18); overflow: hidden;
      min-width: 210px; z-index: 5;
    }
    #rb-help-menu.open { display: block; }
    #rb-help-menu a, #rb-help-menu button {
      display: flex; align-items: center; gap: 10px; padding: 11px 14px; font-size: 12.5px;
      color: #333; text-decoration: none; border-bottom: 1px solid #f0f0f5;
      background: none; border-left: none; border-right: none; border-top: none;
      width: 100%; text-align: left; cursor: pointer; font-family: inherit;
    }
    #rb-help-menu a:last-child, #rb-help-menu button:last-child { border-bottom: none; }
    #rb-help-menu a:hover, #rb-help-menu button:hover { background: #f8f8fc; }

    /* Formulario "hablar con una persona" */
    #rb-contact-form {
      display: none; position: absolute; inset: 0; background: #fff; z-index: 6;
      flex-direction: column;
    }
    #rb-contact-form.open { display: flex; }
    .rb-cf-header {
      background: linear-gradient(135deg, var(--rb-color, #6c63ff), var(--rb-color2, #a78bfa));
      color: #fff; padding: 14px 16px; display: flex; align-items: center;
      justify-content: space-between; flex-shrink: 0; font-size: 14px; font-weight: 600;
    }
    .rb-cf-header button {
      background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff;
      width: 26px; height: 26px; border-radius: 50%; font-size: 13px;
      display: flex; align-items: center; justify-content: center;
    }
    .rb-cf-body { padding: 16px; overflow-y: auto; flex: 1; }
    .rb-cf-body label {
      display: block; font-size: 12px; font-weight: 600; color: #555; margin-bottom: 4px; margin-top: 12px;
    }
    .rb-cf-body label:first-child { margin-top: 0; }
    .rb-cf-body input, .rb-cf-body textarea {
      width: 100%; box-sizing: border-box; padding: 8px 11px; border: 1.5px solid #e5e5ef;
      border-radius: 8px; font-size: 13px; font-family: inherit; outline: none; resize: vertical;
    }
    .rb-cf-body input:focus, .rb-cf-body textarea:focus { border-color: var(--rb-color, #6c63ff); }
    .rb-cf-hint { font-size: 11px; color: #999; margin-top: 10px; }
    .rb-cf-error { font-size: 12px; color: #ef4444; margin-top: 10px; display: none; }
    .rb-cf-error.show { display: block; }
    .rb-cf-submit {
      width: 100%; margin-top: 14px; background: var(--rb-color, #6c63ff); color: #fff;
      border: none; border-radius: 8px; padding: 11px; font-size: 13.5px; font-weight: 600;
      cursor: pointer; transition: filter 0.15s;
    }
    .rb-cf-submit:hover { filter: brightness(1.08); }
    .rb-cf-submit:disabled { opacity: 0.6; cursor: wait; }
    .rb-cf-wa {
      display: block; text-align: center; margin-top: 10px; font-size: 12px;
      color: var(--rb-color, #6c63ff); text-decoration: none;
    }
    .rb-cf-wa:hover { text-decoration: underline; }

    /* Messages */
    #rb-messages {
      flex: 1; overflow-y: auto; padding: 16px;
      display: flex; flex-direction: column; gap: 12px;
      scroll-behavior: smooth;
    }
    #rb-messages::-webkit-scrollbar { width: 4px; }
    #rb-messages::-webkit-scrollbar-thumb { background: #e0e0e0; border-radius: 2px; }

    .rb-msg { display: flex; gap: 8px; align-items: flex-end; }
    .rb-msg.user { flex-direction: row-reverse; }

    .rb-msg-avatar {
      width: 28px; height: 28px; border-radius: 50%;
      background: var(--rb-color, #6c63ff);
      display: flex; align-items: center; justify-content: center;
      font-size: 13px; flex-shrink: 0; color: #fff;
    }
    .rb-msg.user .rb-msg-avatar { background: #f0f0f5; color: #666; }

    .rb-msg-content { max-width: 75%; min-width: 0; }
    .rb-bubble {
      padding: 10px 14px;
      border-radius: 16px;
      font-size: 13.5px;
      line-height: 1.5;
      /* Si la fuente Inter no llega a cargar (red sin acceso a Google Fonts, bastante común en
         redes de organismos), el navegador usa una de reemplazo con métricas distintas y el
         texto puede no entrar en el ancho calculado — esto evita que se salga de la burbuja. */
      overflow-wrap: anywhere;
    }
    .rb-msg.bot .rb-bubble {
      background: var(--rb-bubble-bg, #f5f5f8);
      border-bottom-left-radius: 4px;
      color: #1a1a2e;
    }
    .rb-msg.user .rb-bubble {
      background: var(--rb-color, #6c63ff);
      color: #fff;
      border-bottom-right-radius: 4px;
    }
    .rb-bubble a { color: inherit; font-weight: 600; text-decoration: underline; }

    .rb-sources {
      margin-top: 6px; font-size: 11px; color: #888;
      display: flex; flex-wrap: wrap; gap: 4px;
    }
    .rb-source-tag {
      background: #ebebf5; color: #666; padding: 2px 8px;
      border-radius: 20px; font-size: 11px;
    }

    .rb-time { font-size: 10px; color: #bbb; margin-top: 7px; text-align: right; }

    .rb-contact-prompt { margin-top: 6px; font-size: 11px; color: #999; }
    .rb-contact-chips { display: flex; gap: 6px; margin-top: 5px; flex-wrap: wrap; }
    .rb-contact-chip {
      display: inline-flex; align-items: center; gap: 4px; background: #fff;
      border: 1.5px solid var(--rb-color, #6c63ff); color: var(--rb-color, #6c63ff);
      border-radius: 12px; padding: 5px 10px; font-size: 11.5px; text-decoration: none;
      transition: background 0.15s, color 0.15s;
    }
    .rb-contact-chip:hover { background: var(--rb-color, #6c63ff); color: #fff; }

    .rb-suggestions { display: flex; flex-direction: column; gap: 6px; padding: 0 16px 4px 44px; }
    .rb-suggestion-btn {
      align-self: flex-start; background: #fff; border: 1.5px solid var(--rb-color, #6c63ff);
      color: var(--rb-color, #6c63ff); border-radius: 14px; padding: 7px 12px; font-size: 12.5px;
      text-align: left; cursor: pointer; transition: background 0.15s, color 0.15s;
    }
    .rb-suggestion-btn:hover { background: var(--rb-color, #6c63ff); color: #fff; }

    /* Typing indicator */
    .rb-typing { display: flex; align-items: center; gap: 4px; padding: 10px 14px;
      background: #f5f5f8; border-radius: 16px; border-bottom-left-radius: 4px; width: fit-content; }
    .rb-typing span {
      width: 7px; height: 7px; background: #aaa; border-radius: 50%;
      animation: rbDot 1.4s infinite;
    }
    .rb-typing span:nth-child(2) { animation-delay: 0.2s; }
    .rb-typing span:nth-child(3) { animation-delay: 0.4s; }
    @keyframes rbDot { 0%,80%,100% { transform: scale(0.6); opacity:0.4; } 40% { transform: scale(1); opacity:1; } }

    /* Input area */
    #rb-input-area {
      padding: 12px 16px;
      border-top: 1px solid #f0f0f5;
      display: flex; gap: 8px; align-items: flex-end;
      flex-shrink: 0;
    }
    #rb-input {
      flex: 1; padding: 9px 14px;
      border: 1.5px solid #e8e8f0;
      border-radius: 20px;
      font-size: 13.5px;
      outline: none; resize: none;
      font-family: inherit;
      max-height: 100px;
      line-height: 1.4;
      transition: border-color 0.15s;
    }
    #rb-input:focus { border-color: var(--rb-color, #6c63ff); }
    #rb-send {
      padding: 0;
      width: 38px; height: 38px; border-radius: 50%;
      background: var(--rb-color, #6c63ff);
      border: none; cursor: pointer;
      display: flex; align-items: center; justify-content: center;
      flex-shrink: 0; transition: all 0.15s;
    }
    #rb-send:hover { filter: brightness(1.1); transform: scale(1.05); }
    #rb-send svg { width: 16px; height: 16px; }
    #rb-attach {
      padding: 0;
      width: 38px; height: 38px; border-radius: 50%; flex-shrink: 0;
      background: #f0f0f5; border: none; cursor: pointer; font-size: 16px;
      display: flex; align-items: center; justify-content: center; transition: background 0.15s;
    }
    #rb-attach:hover { background: #e5e5ef; }
    #rb-attach:disabled { opacity: 0.5; cursor: wait; }
    .rb-upload-note { font-size: 11px; color: #999; padding: 0 16px 6px; }

    #rb-footer { padding: 6px 12px 10px; text-align: center; }
    #rb-footer a { font-size: 10px; color: #ccc; text-decoration: none; }
    #rb-footer a:hover { color: #999; }
    /* El logo de Modernización es blanco: va sobre el mismo degradé del header */
    #rb-footer.rb-footer-logo {
      padding: 9px 12px; display: flex; justify-content: center; align-items: center;
      background: linear-gradient(135deg, var(--rb-color, #6c63ff), var(--rb-color2, #a78bfa));
    }
    /* Chat privado: pantalla de ingreso sobre el chat, debajo de la cabecera */
    #rb-header { position: relative; z-index: 2; }
    #rb-login { position: absolute; left: 0; right: 0; bottom: 0; top: 64px; z-index: 1; background: #fff;
      display: none; align-items: center; justify-content: center; padding: 20px; overflow-y: auto; }
    #rb-login.open { display: flex; }
    #rb-login-form { width: 100%; max-width: 300px; text-align: center; }
    #rb-login-title { font-size: 16px; font-weight: 700; color: #222; margin-bottom: 4px; }
    #rb-login-form p { font-size: 13px; color: #666; margin: 0 0 14px; }
    #rb-login-form label { display: block; text-align: left; font-size: 12px; font-weight: 600; color: #555; margin: 10px 0 4px; }
    #rb-login-form input { width: 100%; padding: 10px 12px; border: 1px solid #ddd; border-radius: 10px; font-size: 14px;
      font-family: inherit; outline: none; background: #fff; color: #222; }
    #rb-login-form input:focus { border-color: var(--rb-color, #6c63ff); }
    #rb-login-error { color: #c0392b; font-size: 13px; min-height: 18px; margin-top: 10px; text-align: left; }
    #rb-login-submit { width: 100%; margin-top: 6px; padding: 11px; border: none; border-radius: 10px; cursor: pointer;
      background: var(--rb-color, #6c63ff); color: #fff; font-size: 14px; font-weight: 600; font-family: inherit; }
    #rb-login-submit:disabled { opacity: 0.6; cursor: wait; }
    #rb-logout { background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff; border-radius: 14px;
      padding: 0 12px; height: 28px; font-size: 12px; font-family: inherit; display: none; }
    #rb-logout:hover { background: rgba(255,255,255,0.3); }
    #rb-login-note { font-size: 11px; color: #888; margin-top: 14px; line-height: 1.4; text-align: center; }
    #rb-history-btn { background: rgba(255,255,255,0.18); border: none; cursor: pointer; color: #fff; border-radius: 14px;
      padding: 0 10px; height: 28px; font-size: 13px; font-family: inherit; display: none; }
    #rb-history-btn:hover { background: rgba(255,255,255,0.3); }
    /* Historial del usuario: sus conversaciones, debajo de la cabecera */
    #rb-history { position: absolute; left: 0; right: 0; bottom: 0; top: 64px; z-index: 1; background: #f8f8fc;
      display: none; flex-direction: column; }
    #rb-history.open { display: flex; }
    #rb-history-top { display: flex; align-items: center; gap: 8px; padding: 10px 14px; background: #fff; border-bottom: 1px solid #eee; }
    #rb-history-top strong { flex: 1; font-size: 14px; color: #222; }
    #rb-history-top button { border: none; cursor: pointer; font-family: inherit; font-size: 12px; border-radius: 14px; padding: 6px 12px; }
    #rb-history-new { background: var(--rb-color, #6c63ff); color: #fff; font-weight: 600; }
    #rb-history-close { background: #eee; color: #444; }
    #rb-history-list { flex: 1; overflow-y: auto; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
    .rb-history-item { text-align: left; background: #fff; border: 1px solid #e5e5ef; border-radius: 12px; padding: 10px 12px;
      cursor: pointer; font-family: inherit; }
    .rb-history-item:hover { border-color: var(--rb-color, #6c63ff); }
    .rb-history-item .t { display: block; font-size: 13px; color: #222; overflow-wrap: anywhere; }
    .rb-history-item .d { display: block; font-size: 11px; color: #888; margin-top: 3px; }
    .rb-history-empty { text-align: center; color: #888; font-size: 13px; padding: 24px 0; }
    #rb-footer-logo { max-height: 26px; max-width: 75%; width: auto; object-fit: contain; display: block; }
  `;

  // ─── Matriabot Widget Class ────────────────────────────────────
  class MatriabotWidget {
    constructor(config) {
      this.config = {
        botId: config.botId,
        apiUrl: (config.apiUrl || 'http://localhost:8000').replace(/\/$/, ''),
        primaryColor: config.primaryColor || '#6c63ff',
        secondaryColor: config.secondaryColor || '#a78bfa',
        position: config.position || 'bottom-right',
        botName: config.botName || 'Asistente',
        welcomeMessage: config.welcomeMessage || '¡Hola! ¿En qué puedo ayudarte?',
        botAvatar: config.botAvatar || '🤖',
        govLogoUrl: config.govLogoUrl || null,
        footerLogoUrl: config.footerLogoUrl || null,
        contactEmail: config.contactEmail || null,
        contactWhatsapp: config.contactWhatsapp || null,  // solo dígitos con código de país
        allowUserUploads: !!config.allowUserUploads,  // permite subir un PDF en el chat
        chatUploadMaxMb: config.chatUploadMaxMb || 8,
        orgLogoUrl: config.orgLogoUrl || null,
        suggestedQuestions: Array.isArray(config.suggestedQuestions) ? config.suggestedQuestions.slice(0,4) : [],
        forms: Array.isArray(config.forms) ? config.forms : [],  // formularios activos del bot
        showBranding: config.showBranding !== false,
        apiKey: config.apiKey || null,
        requireLogin: !!config.requireLogin,  // chat privado: pide usuario y contraseña antes de conversar
      };
      this.sessionId = this._getSessionId();
      this.token = this._loadToken();
      this.isOpen = false;
      this.isTyping = false;
      this.messages = [];
      this._injectStyles();
      this._render();
      this._bindEvents();
      this._bindLogin();
    }

    // ─── Chat privado (bots con login) ────────────────────────────
    // El token de sesión vive solo en esta pestaña (sessionStorage) y es por bot.
    _tokenKey() { return 'matriabot_chat_token_' + this.config.botId; }
    _loadToken() {
      try { return sessionStorage.getItem(this._tokenKey()); } catch (e) { return null; }
    }
    _saveToken(token) {
      // Al salir (o vencerse la sesión) se borra lo que quedó en pantalla: en una computadora compartida
      // la persona siguiente no tiene que ver el chat de la anterior.
      if (!token && this.token) { this._closeHistory(); this._resetChat(); }
      this.token = token || null;
      try {
        if (token) sessionStorage.setItem(this._tokenKey(), token); else sessionStorage.removeItem(this._tokenKey());
      } catch (e) { /* sin storage: la sesión dura lo que dure esta página */ }
      const logout = document.getElementById('rb-logout');
      if (logout) logout.style.display = (this.config.requireLogin && token) ? 'inline-block' : 'none';
      const hist = document.getElementById('rb-history-btn');
      if (hist) hist.style.display = (this.config.requireLogin && token) ? 'inline-block' : 'none';
    }
    _showLogin(msg) {
      const overlay = document.getElementById('rb-login');
      if (!overlay) return;
      this._positionLogin();
      document.getElementById('rb-login-error').textContent = msg || '';
      overlay.classList.add('open');
      if (this.isOpen) setTimeout(() => document.getElementById('rb-login-user').focus(), 50);
    }
    // Debajo de la cabecera (deja a la vista el botón de cerrar). Con la ventana cerrada la altura
    // medida es 0: en ese caso queda el valor por defecto del CSS y se recalcula al abrir.
    _positionLogin() {
      const overlay = document.getElementById('rb-login'), h = document.getElementById('rb-header').offsetHeight;
      if (overlay && h) overlay.style.top = h + 'px';
    }
    _hideLogin() { document.getElementById('rb-login')?.classList.remove('open'); }

    // ─── Historial del usuario (chat privado) ─────────────────────
    _resetChat() {
      if (!this.elements) return;
      this.elements.messages.innerHTML = '';
      this.messages = [];
      this.sessionId = this._newSessionId();
      this._appendMessage('bot', this.config.welcomeMessage);
      this._renderSuggestions();
    }
    _closeHistory() { document.getElementById('rb-history')?.classList.remove('open'); }
    async _openHistory() {
      const panel = document.getElementById('rb-history'), list = document.getElementById('rb-history-list');
      panel.style.top = document.getElementById('rb-header').offsetHeight + 'px';
      list.innerHTML = '<div class="rb-history-empty">Cargando…</div>';
      panel.classList.add('open');
      try {
        const res = await this._fetch(`${this.config.apiUrl}/api/v1/chat/${this.config.botId}/conversations`,
          { headers: this.config.apiKey ? { 'X-API-Key': this.config.apiKey } : {} });
        if (!res.ok) throw new Error();
        const convs = await res.json();
        list.innerHTML = convs.length ? convs.map(c =>
          `<button type="button" class="rb-history-item" data-id="${this._escapeHtml(c.id)}"><span class="t">${this._escapeHtml(c.title)}</span>` +
          `<span class="d">${this._escapeHtml(new Date(c.last_activity).toLocaleString('es'))} · ${c.total_messages} mensajes</span></button>`
        ).join('') : '<div class="rb-history-empty">Todavía no tenés conversaciones guardadas.</div>';
      } catch (e) {
        if (this.token) list.innerHTML = '<div class="rb-history-empty">No se pudo cargar el historial. Probá de nuevo.</div>';
      }
    }
    async _loadConversation(id) {
      try {
        const res = await this._fetch(`${this.config.apiUrl}/api/v1/chat/${this.config.botId}/conversations/${encodeURIComponent(id)}`,
          { headers: this.config.apiKey ? { 'X-API-Key': this.config.apiKey } : {} });
        if (!res.ok) throw new Error();
        const conv = await res.json();
        this.elements.messages.innerHTML = '';
        this.messages = [];
        this.sessionId = conv.session_id;  // seguir escribiendo continúa ESTA conversación
        try { sessionStorage.setItem('matriabot_session', conv.session_id); } catch (e) { /* ver _newSessionId */ }
        conv.messages.forEach(m => this._appendMessage(m.role === 'assistant' ? 'bot' : 'user', m.content, [], false, false, m.created_at));
        this._closeHistory();
        this.elements.input.focus();
      } catch (e) {
        document.getElementById('rb-history-list').insertAdjacentHTML('afterbegin', '<div class="rb-history-empty">No se pudo abrir la conversación.</div>');
      }
    }
    // Todos los pedidos al chat pasan por acá: agrega el token y, si el servidor responde 401
    // (sesión vencida o inexistente), vuelve a pedir el ingreso.
    async _fetch(url, opts = {}) {
      const headers = { ...(opts.headers || {}) };
      if (this.token) headers['Authorization'] = 'Bearer ' + this.token;
      const res = await fetch(url, { ...opts, headers });
      if (res.status === 401 && this.config.requireLogin) {
        this._saveToken(null);
        this._showLogin('Tu sesión venció. Ingresá de nuevo.');
      }
      return res;
    }
    _loginHtml() {
      if (!this.config.requireLogin) return '';
      return `
        <div id="rb-login" role="group" aria-label="Ingreso al chat">
          <form id="rb-login-form" autocomplete="on">
            <div id="rb-login-title">Este asistente es privado</div>
            <p>Ingresá con tu usuario y contraseña.</p>
            <label for="rb-login-user">Usuario</label>
            <input type="text" id="rb-login-user" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="100" required>
            <label for="rb-login-pass">Contraseña</label>
            <input type="password" id="rb-login-pass" name="password" autocomplete="current-password" maxlength="128" required>
            <div id="rb-login-error" role="alert"></div>
            <button type="submit" id="rb-login-submit">Ingresar</button>
            <div id="rb-login-note">Tus conversaciones quedan registradas y pueden ser revisadas por los administradores del servicio.</div>
          </form>
        </div>
        <div id="rb-history" role="group" aria-label="Mis conversaciones">
          <div id="rb-history-top">
            <strong>Mis conversaciones</strong>
            <button type="button" id="rb-history-new">＋ Nueva</button>
            <button type="button" id="rb-history-close">Cerrar</button>
          </div>
          <div id="rb-history-list"></div>
        </div>`;
    }
    _bindLogin() {
      if (!this.config.requireLogin) return;
      document.getElementById('rb-logout')?.addEventListener('click', () => { this._saveToken(null); this._showLogin(''); });
      document.getElementById('rb-history-btn')?.addEventListener('click', () => this._openHistory());
      document.getElementById('rb-history-close')?.addEventListener('click', () => this._closeHistory());
      document.getElementById('rb-history-new')?.addEventListener('click', () => { this._resetChat(); this._closeHistory(); });
      document.getElementById('rb-history-list')?.addEventListener('click', ev => {
        const item = ev.target.closest('.rb-history-item');
        if (item) this._loadConversation(item.dataset.id);
      });
      document.getElementById('rb-login-form').addEventListener('submit', async ev => {
        ev.preventDefault();
        const btn = document.getElementById('rb-login-submit'), err = document.getElementById('rb-login-error');
        btn.disabled = true; err.textContent = '';
        try {
          const headers = { 'Content-Type': 'application/json' };
          if (this.config.apiKey) headers['X-API-Key'] = this.config.apiKey;
          const res = await fetch(`${this.config.apiUrl}/api/v1/chat/${this.config.botId}/login`, {
            method: 'POST', headers,
            body: JSON.stringify({
              username: document.getElementById('rb-login-user').value,
              password: document.getElementById('rb-login-pass').value,
            }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) { err.textContent = data.detail || 'No se pudo ingresar. Probá de nuevo.'; return; }
          document.getElementById('rb-login-pass').value = '';
          this._saveToken(data.token);
          this._hideLogin();
          this.elements.input.focus();
        } catch (e) {
          err.textContent = 'No se pudo conectar. Probá de nuevo en unos minutos.';
        } finally { btn.disabled = false; }
      });
      this._saveToken(this.token);  // muestra "Salir" si ya había sesión en esta pestaña
      if (!this.token) this._showLogin('');
    }

    _getSessionId() {
      let sid = sessionStorage.getItem('matriabot_session');
      if (!sid) sid = this._newSessionId();
      return sid;
    }
    _newSessionId() {
      const sid = 'sess_' + Math.random().toString(36).slice(2) + Date.now().toString(36);
      try { sessionStorage.setItem('matriabot_session', sid); } catch (e) { /* sin storage: dura lo que la página */ }
      return sid;
    }

    _injectStyles() {
      if (document.getElementById('matriabot-styles')) return;
      const style = document.createElement('style');
      style.id = 'matriabot-styles';
      style.textContent = CSS.replace(/var\(--rb-color, #6c63ff\)/g, `var(--rb-color, ${this.config.primaryColor})`);
      document.head.appendChild(style);

      // Set CSS vars
      document.documentElement.style.setProperty('--rb-color', this.config.primaryColor);
      document.documentElement.style.setProperty('--rb-color2', this.config.secondaryColor);
      document.documentElement.style.setProperty('--rb-bubble-bg', this._tintColor(this.config.secondaryColor, 0.85));
    }

    // Mezcla un color hex con blanco (amount=1 -> blanco puro) para un tono pastel
    // siempre legible con texto oscuro, sin importar cuán saturado sea el color elegido.
    _tintColor(hexColor, amount = 0.85) {
      let h = (hexColor || '').replace('#', '');
      if (h.length === 3) h = h.split('').map(c => c + c).join('');
      if (!/^[0-9a-fA-F]{6}$/.test(h)) return '#f5f5f8';
      const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
      const mix = c => Math.round(c + (255 - c) * amount).toString(16).padStart(2, '0');
      return `#${mix(r)}${mix(g)}${mix(b)}`;
    }

    _render() {
      const container = document.createElement('div');
      container.id = 'matriabot-container';
      container.innerHTML = `
        <!-- Trigger Button -->
        <button id="matriabot-trigger" class="${this.config.position}" aria-label="Abrir chat">
          <span id="rb-trigger-icon">${this._triggerIconHtml()}</span>
          <span id="matriabot-badge">1</span>
        </button>

        <!-- Chat Window -->
        <div id="matriabot-window" class="${this.config.position}" role="dialog" aria-label="Chat con ${this._escapeHtml(this.config.botName)}">
          <div id="rb-header">
            ${this._govLogoHtml()}
            ${this._orgLogoHtml()}
            <div id="rb-avatar">${this._avatarHtml(this.config.botAvatar)}</div>
            <div id="rb-header-info">
              <div id="rb-bot-name">${this._escapeHtml(this.config.botName)}</div>
              <div id="rb-status"><span class="rb-dot"></span> En línea</div>
            </div>
            ${this.config.requireLogin ? '<button type="button" id="rb-history-btn" title="Mis conversaciones" aria-label="Mis conversaciones">🕘</button><button type="button" id="rb-logout" aria-label="Cerrar sesión">Salir</button>' : ''}
            ${this._helpButtonHtml()}
            <button id="rb-close-btn" aria-label="Cerrar">✕</button>
          </div>
          ${this._helpMenuHtml()}
          ${this._contactFormHtml()}
          ${this._botFormHtml()}

          <div id="rb-messages" role="log" aria-live="polite"></div>

          <div id="rb-input-area">
            ${this.config.allowUserUploads ? `<input type="file" id="rb-file-input" accept="application/pdf" style="display:none">
            <button type="button" id="rb-attach" aria-label="Adjuntar PDF" title="Adjuntar PDF">📎</button>` : ''}
            <textarea id="rb-input" placeholder="Escribe tu pregunta..." rows="1" maxlength="2000"></textarea>
            <button id="rb-send" aria-label="Enviar">
              <svg fill="none" stroke="#fff" stroke-width="2" viewBox="0 0 24 24">
                <line x1="22" y1="2" x2="11" y2="13"></line>
                <polygon points="22 2 15 22 11 13 2 9 22 2"></polygon>
              </svg>
            </button>
          </div>

          ${this._footerHtml()}
          ${this._loginHtml()}
        </div>
      `;
      document.body.appendChild(container);
      this.elements = {
        trigger: document.getElementById('matriabot-trigger'),
        window: document.getElementById('matriabot-window'),
        messages: document.getElementById('rb-messages'),
        input: document.getElementById('rb-input'),
        send: document.getElementById('rb-send'),
        badge: document.getElementById('matriabot-badge'),
        triggerIcon: document.getElementById('rb-trigger-icon'),
      };
      this._addWelcomeMessage();
    }

    _addWelcomeMessage() {
      this._appendMessage('bot', this.config.welcomeMessage);
      this._renderSuggestions();
      // Show badge after 2s
      setTimeout(() => {
        this.elements.badge.style.display = 'flex';
      }, 2000);
    }

    _renderSuggestions() {
      if (!this.config.suggestedQuestions.length) return;
      const wrap = document.createElement('div');
      wrap.className = 'rb-suggestions';
      wrap.id = 'rb-suggestions';
      wrap.innerHTML = this.config.suggestedQuestions
        .map(q => `<button type="button" class="rb-suggestion-btn">${this._escapeHtml(q)}</button>`)
        .join('');
      // Al tocar una sugerencia se copia al campo de texto (para editarla o completarla) y NO se envía
      wrap.querySelectorAll('.rb-suggestion-btn').forEach((btn, i) => {
        btn.addEventListener('click', () => {
          this.elements.input.value = this.config.suggestedQuestions[i];
          this.elements.input.style.height = 'auto';
          this.elements.input.style.height = Math.min(this.elements.input.scrollHeight, 100) + 'px';
          this.elements.input.focus();
        });
      });
      this.elements.messages.appendChild(wrap);
      this.elements.messages.scrollTop = this.elements.messages.scrollHeight;
    }

    _bindEvents() {
      this.elements.trigger.addEventListener('click', () => this.toggle());
      document.getElementById('rb-close-btn').addEventListener('click', () => this.close());
      const helpBtn = document.getElementById('rb-help-btn');
      if (helpBtn) {
        const menu = document.getElementById('rb-help-menu');
        helpBtn.addEventListener('click', e => { e.stopPropagation(); menu.classList.toggle('open'); });
        document.addEventListener('click', () => menu.classList.remove('open'));
      }
      document.querySelector('#rb-help-menu .rb-contact-form-btn')?.addEventListener('click', () => this._openContactForm());
      document.getElementById('rb-cf-close')?.addEventListener('click', () => this._closeContactForm());
      document.getElementById('rb-cf-submit')?.addEventListener('click', () => this._submitContactForm());
      document.getElementById('rb-help-menu')?.addEventListener('click', e => {
        const btn = e.target.closest('.rb-bot-form-btn');
        if (btn) this._openBotForm(btn.dataset.formId);
      });
      document.getElementById('rb-bf-close')?.addEventListener('click', () => this._closeBotForm());
      document.getElementById('rb-bf-submit')?.addEventListener('click', () => this._submitBotForm());

      this.elements.send.addEventListener('click', () => this._sendMessage());
      this.elements.input.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); this._sendMessage(); }
      });

      const attachBtn = document.getElementById('rb-attach');
      if (attachBtn) {
        const fileInput = document.getElementById('rb-file-input');
        attachBtn.addEventListener('click', () => fileInput.click());
        fileInput.addEventListener('change', () => {
          if (fileInput.files[0]) this._uploadPdf(fileInput.files[0]);
          fileInput.value = '';
        });
      }

      // Auto-resize textarea
      this.elements.input.addEventListener('input', () => {
        this.elements.input.style.height = 'auto';
        this.elements.input.style.height = Math.min(this.elements.input.scrollHeight, 100) + 'px';
      });
    }

    toggle() { this.isOpen ? this.close() : this.open(); }

    open() {
      this.isOpen = true;
      this.elements.window.classList.add('open');
      this._positionLogin();
      this.elements.triggerIcon.innerHTML = '✕';
      this.elements.badge.style.display = 'none';
      setTimeout(() => {
        const login = document.getElementById('rb-login');
        (login && login.classList.contains('open') ? document.getElementById('rb-login-user') : this.elements.input).focus();
      }, 300);
    }

    close() {
      this.isOpen = false;
      this.elements.window.classList.remove('open');
      this.elements.triggerIcon.innerHTML = this._triggerIconHtml();
    }

    async _sendMessage() {
      const text = this.elements.input.value.trim();
      if (!text || this.isTyping) return;

      this.elements.input.value = '';
      this.elements.input.style.height = 'auto';
      this._appendMessage('user', text);
      this._showTyping();
      this.isTyping = true;

      try {
        const headers = { 'Content-Type': 'application/json' };
        if (this.config.apiKey) headers['X-API-Key'] = this.config.apiKey;
        const res = await this._fetch(`${this.config.apiUrl}/api/v1/chat/${this.config.botId}`, {
          method: 'POST',
          headers,
          body: JSON.stringify({ message: text, session_id: this.sessionId }),
        });

        // Si la respuesta no es JSON válido (ej. una página de error de un proxy por timeout),
        // res.json() tira acá y cae al catch de abajo — ahí NO hay un "detail" curado que
        // mostrar, por eso ese caso usa el mensaje genérico (nunca el error técnico crudo).
        const data = await res.json();
        this._hideTyping();

        if (!res.ok) {
          // Mensaje curado del backend (ej. "no disponible", límite mensual): sí es seguro mostrarlo.
          this._appendMessage('bot', data.detail || 'Error del servidor', [], true, true);
          return;
        }
        this._appendMessage('bot', data.answer, data.sources || [], false, data.suggest_contact);
      } catch(err) {
        this._hideTyping();
        // Fallo de red o respuesta no-JSON (ej. timeout del proxy): mensaje genérico, nunca el
        // texto técnico del error — y se ofrece el contacto humano si el bot lo tiene configurado.
        this._appendMessage('bot', 'Uy, tuve un problema técnico y no pude responder. Probá de nuevo en unos minutos.', [], true, true);
      } finally {
        this.isTyping = false;
      }
    }

    async _uploadPdf(file) {
      if (this.isTyping) return;
      // No confiamos solo en file.type (algunos navegadores/SO lo dejan vacío o distinto para
      // PDFs); la extensión alcanza para el chequeo rápido del cliente, el servidor valida la
      // firma real del archivo.
      if (file.type && file.type !== 'application/pdf' && !/\.pdf$/i.test(file.name)) {
        this._appendMessage('bot', 'Solo se aceptan archivos PDF.', [], true);
        return;
      }
      if (file.size > this.config.chatUploadMaxMb * 1024 * 1024) {
        this._appendMessage('bot', `El archivo supera el límite de ${this.config.chatUploadMaxMb}MB.`, [], true);
        return;
      }

      this._appendMessage('user', `📎 ${file.name}`);
      this._showTyping();
      this.isTyping = true;
      document.getElementById('rb-attach').disabled = true;

      try {
        const formData = new FormData();
        formData.append('file', file);
        formData.append('session_id', this.sessionId);
        const headers = {};
        if (this.config.apiKey) headers['X-API-Key'] = this.config.apiKey;
        const res = await this._fetch(`${this.config.apiUrl}/api/v1/chat/${this.config.botId}/upload`, {
          method: 'POST', headers, body: formData,
        });
        const data = await res.json();
        this._hideTyping();
        if (!res.ok) throw new Error(data.detail || 'Error al procesar el documento');
        this._appendMessage('bot', data.message);
      } catch(err) {
        this._hideTyping();
        this._appendMessage('bot', `No pude procesar el documento. ${err.message}`, [], true);
      } finally {
        this.isTyping = false;
        const btn = document.getElementById('rb-attach');
        if (btn) btn.disabled = false;
      }
    }

    _appendMessage(role, content, sources = [], isError = false, suggestContact = false, at = null) {
      const el = document.createElement('div');
      el.className = `rb-msg ${role}`;

      const time = (at ? new Date(at) : new Date()).toLocaleTimeString('es', { hour: '2-digit', minute: '2-digit' });
      const sourcesHtml = sources.length
        ? `<div class="rb-sources">${sources.map(s => `<span class="rb-source-tag">📎 ${this._escapeHtml(s)}</span>`).join('')}</div>`
        : '';
      const contactHtml = suggestContact ? this._contactChipsHtml() : '';

      el.innerHTML = `
        <div class="rb-msg-avatar">${role === 'bot' ? this._avatarHtml(this.config.botAvatar) : '👤'}</div>
        <div class="rb-msg-content">
          <div class="rb-bubble${isError ? ' style="background:#fff0f0;color:#ef4444"' : ''}">${this._renderMessageContent(content)}${sourcesHtml}</div>
          <div class="rb-time">${time}</div>
          ${contactHtml}
        </div>`;

      this.elements.messages.appendChild(el);
      this.elements.messages.scrollTop = this.elements.messages.scrollHeight;
      this.messages.push({ role, content, time });

      // El chip "Formulario" se arma dinámicamente (no existe al bindear _bindEvents).
      el.querySelector('.rb-contact-form-btn')?.addEventListener('click', () => this._openContactForm());
    }

    // Chips de contacto inline, debajo de un mensaje puntual donde el bot no encontró la
    // respuesta (suggest_contact del backend). Vacío si el bot no tiene contacto configurado.
    _contactChipsHtml() {
      if (!this.config.contactEmail && !this.config.contactWhatsapp) return '';
      const items = ['<button type="button" class="rb-contact-chip rb-contact-form-btn">📝 Formulario</button>'];
      if (this.config.contactWhatsapp) {
        items.push(`<a class="rb-contact-chip" href="https://wa.me/${this._escapeHtml(this.config.contactWhatsapp)}" target="_blank" rel="noopener">🟢 WhatsApp</a>`);
      }
      return `<div class="rb-contact-prompt">¿No era lo que buscabas?<div class="rb-contact-chips">${items.join('')}</div></div>`;
    }

    _openContactForm() {
      const menu = document.getElementById('rb-help-menu');
      if (menu) menu.classList.remove('open');
      const form = document.getElementById('rb-contact-form');
      if (!form) return;
      form.classList.add('open');
      document.getElementById('rb-cf-error').classList.remove('show');
      setTimeout(() => document.getElementById('rb-cf-name').focus(), 100);
    }

    _closeContactForm() {
      document.getElementById('rb-contact-form')?.classList.remove('open');
    }

    async _submitContactForm() {
      const name = document.getElementById('rb-cf-name').value.trim();
      const email = document.getElementById('rb-cf-email').value.trim();
      const phone = document.getElementById('rb-cf-phone').value.trim();
      const question = document.getElementById('rb-cf-question').value.trim();
      const errorEl = document.getElementById('rb-cf-error');
      const showError = msg => { errorEl.textContent = msg; errorEl.classList.add('show'); };
      errorEl.classList.remove('show');

      if (!name) return showError('Contanos tu nombre.');
      if (!question) return showError('Contanos tu consulta.');
      if (!email && !phone) return showError('Dejanos un email o un teléfono para poder responderte.');

      const submitBtn = document.getElementById('rb-cf-submit');
      submitBtn.disabled = true;
      submitBtn.textContent = 'Enviando...';
      try {
        const headers = { 'Content-Type': 'application/json' };
        if (this.config.apiKey) headers['X-API-Key'] = this.config.apiKey;
        const res = await this._fetch(`${this.config.apiUrl}/api/v1/chat/${this.config.botId}/contact-request`, {
          method: 'POST', headers,
          body: JSON.stringify({ name, email: email || null, phone: phone || null, question, session_id: this.sessionId }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'No se pudo enviar la consulta');

        this._closeContactForm();
        ['rb-cf-name', 'rb-cf-email', 'rb-cf-phone', 'rb-cf-question'].forEach(id => { document.getElementById(id).value = ''; });
        this._appendMessage('bot', data.message);
      } catch(err) {
        showError(err.message);
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = 'Enviar consulta';
      }
    }

    _showTyping() {
      const el = document.createElement('div');
      el.className = 'rb-msg bot';
      el.id = 'rb-typing-indicator';
      el.innerHTML = `
        <div class="rb-msg-avatar">${this._avatarHtml(this.config.botAvatar)}</div>
        <div class="rb-typing"><span></span><span></span><span></span></div>`;
      this.elements.messages.appendChild(el);
      this.elements.messages.scrollTop = this.elements.messages.scrollHeight;
    }

    _hideTyping() {
      document.getElementById('rb-typing-indicator')?.remove();
    }

    // Ícono de la burbuja cerrada: el avatar del bot si subió una imagen, el 💬 de siempre si no.
    // botAvatar siempre tiene un valor (cae en el emoji 🤖 por defecto): no alcanza con chequear
    // que exista, hay que chequear que sea una imagen de verdad — si no, todos los bots sin avatar
    // propio mostrarían el robot en vez del globo de chat de siempre.
    _triggerIconHtml() {
      return this._isImageAvatar(this.config.botAvatar) ? this._avatarHtml(this.config.botAvatar) : '💬';
    }

    _isImageAvatar(value) {
      return typeof value === 'string' && (/^https?:\/\//.test(value) || value.startsWith('/'));
    }

    _avatarHtml(value) {
      if (!value) return '🤖';
      if (this._isImageAvatar(value)) {
        const src = value.startsWith('/') ? this.config.apiUrl + value : value;
        return `<img src="${this._escapeHtml(src)}" style="width:100%;height:100%;border-radius:50%;object-fit:cover;display:block">`;
      }
      return this._escapeHtml(value);
    }

    _govLogoHtml() {
      if (!this.config.govLogoUrl) return '';
      const url = this.config.govLogoUrl;
      const src = url.startsWith('/') ? this.config.apiUrl + url : url;
      return `<img id="rb-gov-logo" src="${this._escapeHtml(src)}" alt="Gobierno de Salta">`;
    }

    _helpButtonHtml() {
      if (!this.config.contactEmail && !this.config.contactWhatsapp && !this.config.forms.length) return '';
      return '<button type="button" id="rb-help-btn" aria-label="Más opciones" title="Más opciones">🆘</button>';
    }

    _helpMenuHtml() {
      if (!this.config.contactEmail && !this.config.contactWhatsapp && !this.config.forms.length) return '';
      const items = [];
      if (this.config.contactEmail || this.config.contactWhatsapp) {
        items.push('<button type="button" class="rb-contact-form-btn">📝 Completar formulario</button>');
        if (this.config.contactWhatsapp) {
          items.push(`<a href="https://wa.me/${this._escapeHtml(this.config.contactWhatsapp)}" target="_blank" rel="noopener">🟢 Escribir por WhatsApp</a>`);
        }
      }
      for (const form of this.config.forms) {
        items.push(`<button type="button" class="rb-bot-form-btn" data-form-id="${this._escapeHtml(form.id)}">📋 ${this._escapeHtml(form.title)}</button>`);
      }
      return `<div id="rb-help-menu">${items.join('')}</div>`;
    }

    // Un campo del formulario dinámico (texto/número/email/archivo, los define el admin).
    _botFormFieldRowHtml(field) {
      const id = `rb-bf-f-${field.key}`;
      const req = field.required ? ' *' : '';
      const help = field.help_text
        ? `<div style="font-size:11px;color:#999;margin-top:2px">${this._escapeHtml(field.help_text)}</div>` : '';
      const input = field.field_type === 'file'
        ? `<input type="file" id="${id}" accept="application/pdf,image/jpeg,image/png">`
        : `<input type="${field.field_type === 'number' ? 'number' : field.field_type === 'email' ? 'email' : 'text'}" id="${id}" maxlength="1000">`;
      return `<label for="${id}">${this._escapeHtml(field.label)}${req}</label>${input}${help}`;
    }

    // Overlay genérico: un solo markup para todos los formularios del bot, el contenido se arma
    // al abrir cada uno (_openBotForm) según su esquema.
    _botFormHtml() {
      if (!this.config.forms.length) return '';
      return `
        <div id="rb-bot-form">
          <div class="rb-cf-header">
            <span id="rb-bf-title">Formulario</span>
            <button type="button" id="rb-bf-close" aria-label="Cerrar">✕</button>
          </div>
          <div class="rb-cf-body">
            <div id="rb-bf-description" style="font-size:12.5px;color:#666;margin-bottom:10px"></div>
            <div id="rb-bf-fields"></div>
            <div class="rb-cf-error" id="rb-bf-error"></div>
            <button type="button" class="rb-cf-submit" id="rb-bf-submit">Enviar</button>
          </div>
        </div>`;
    }

    _openBotForm(formId) {
      const form = this.config.forms.find(f => f.id === formId);
      if (!form) return;
      document.getElementById('rb-help-menu')?.classList.remove('open');
      this._currentBotForm = form;
      document.getElementById('rb-bf-title').textContent = form.title;
      const desc = document.getElementById('rb-bf-description');
      desc.textContent = form.description || '';
      desc.style.display = form.description ? '' : 'none';
      document.getElementById('rb-bf-fields').innerHTML = form.fields.map(f => this._botFormFieldRowHtml(f)).join('');
      const overlay = document.getElementById('rb-bot-form');
      if (!overlay) return;
      overlay.classList.add('open');
      document.getElementById('rb-bf-error').classList.remove('show');
      setTimeout(() => document.getElementById('rb-bf-fields').querySelector('input')?.focus(), 100);
    }

    _closeBotForm() {
      document.getElementById('rb-bot-form')?.classList.remove('open');
    }

    async _submitBotForm() {
      const form = this._currentBotForm;
      if (!form) return;
      const errorEl = document.getElementById('rb-bf-error');
      const showError = msg => { errorEl.textContent = msg; errorEl.classList.add('show'); };
      errorEl.classList.remove('show');

      const fd = new FormData();
      fd.append('session_id', this.sessionId);
      for (const field of form.fields) {
        const el = document.getElementById(`rb-bf-f-${field.key}`);
        if (field.field_type === 'file') {
          const file = el?.files?.[0];
          if (!file) { if (field.required) return showError(`Falta adjuntar: ${field.label}`); continue; }
          fd.append(`file_${field.key}`, file);
        } else {
          const value = (el?.value || '').trim();
          if (!value) { if (field.required) return showError(`Falta completar: ${field.label}`); continue; }
          fd.append(`field_${field.key}`, value);
        }
      }

      const submitBtn = document.getElementById('rb-bf-submit');
      submitBtn.disabled = true;
      submitBtn.textContent = 'Enviando...';
      try {
        const headers = {};
        if (this.config.apiKey) headers['X-API-Key'] = this.config.apiKey;
        const res = await this._fetch(`${this.config.apiUrl}/api/v1/chat/${this.config.botId}/forms/${form.id}/submit`, {
          method: 'POST', headers, body: fd,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'No se pudo enviar el formulario');
        this._closeBotForm();
        this._appendMessage('bot', data.message);
      } catch(err) {
        showError(err.message);
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = 'Enviar';
      }
    }

    // Panel del formulario "hablar con una persona" (overlay dentro de la ventana del chat).
    _contactFormHtml() {
      if (!this.config.contactEmail && !this.config.contactWhatsapp) return '';
      const waLink = this.config.contactWhatsapp
        ? `<a class="rb-cf-wa" href="https://wa.me/${this._escapeHtml(this.config.contactWhatsapp)}" target="_blank" rel="noopener">🟢 O escribinos directo por WhatsApp</a>`
        : '';
      return `
        <div id="rb-contact-form">
          <div class="rb-cf-header">
            <span>Hablar con una persona</span>
            <button type="button" id="rb-cf-close" aria-label="Cerrar">✕</button>
          </div>
          <div class="rb-cf-body">
            <label for="rb-cf-name">Nombre</label>
            <input type="text" id="rb-cf-name" maxlength="200">
            <label for="rb-cf-email">Email</label>
            <input type="email" id="rb-cf-email">
            <label for="rb-cf-phone">Teléfono</label>
            <input type="tel" id="rb-cf-phone" placeholder="Con código de país, ej: 5493871234567">
            <label for="rb-cf-question">Tu consulta</label>
            <textarea id="rb-cf-question" rows="4" maxlength="2000"></textarea>
            <div class="rb-cf-hint">Dejanos un email o un teléfono para poder responderte.</div>
            <div class="rb-cf-error" id="rb-cf-error"></div>
            <button type="button" class="rb-cf-submit" id="rb-cf-submit">Enviar consulta</button>
            ${waLink}
          </div>
        </div>`;
    }

    // Pie del chat: logo de Modernización si está cargado; si no, el "Powered by" (si showBranding)
    _footerHtml() {
      const url = this.config.footerLogoUrl;
      if (url) {
        const src = url.startsWith('/') ? this.config.apiUrl + url : url;
        return `<div id="rb-footer" class="rb-footer-logo"><img id="rb-footer-logo" src="${this._escapeHtml(src)}" alt="Modernización"></div>`;
      }
      return this.config.showBranding ? '<div id="rb-footer"><a href="#" target="_blank">Powered by Matriabot</a></div>' : '';
    }

    _orgLogoHtml() {
      if (!this.config.orgLogoUrl) return '';
      const url = this.config.orgLogoUrl;
      const src = url.startsWith('/') ? this.config.apiUrl + url : url;
      return `<img id="rb-org-logo" src="${this._escapeHtml(src)}" alt="Logo del organismo">`;
    }

    _escapeHtml(str) {
      return str.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
               .replace(/"/g,'&quot;').replace(/\n/g,'<br>');
    }

    // Texto del bot ya escapado y con formato: enlaces markdown [texto](url) (recursos descargables
    // que arma el backend, tel:, mailto:), URLs sueltas, correos, teléfonos/WhatsApp, negrita
    // (*x*, **x**) y viñetas. Corre DESPUÉS de escapar, así solo linkea texto ya seguro; una URL
    // relativa ("/static/...") se resuelve con apiUrl, igual que bot_avatar_url — necesario para
    // que el link funcione embebido en un sitio de terceros. Misma lógica que linkify/fmtText de
    // la página de chat (routers.py): un solo replace con alternativas, para no linkear dos veces.
    _renderMessageContent(content) {
      const LINK_RE = /\[([^\[\]]+)\]\((\/[^\s()]+|(?:https?:\/\/|tel:|mailto:)[^\s()]+)\)|(https?:\/\/[^\s<>()]+)|([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})|(\(?\+?\d[\d\s().-]{7,}\d)/g;
      const a = (href, text) => `<a href="${href}" target="_blank" rel="noopener">${text}</a>`;
      // _escapeHtml deja los saltos de línea como <br>; se vuelven \n para formatear por línea
      const escaped = this._escapeHtml(content).replace(/<br>/g, '\n');
      return escaped
        .replace(LINK_RE, (m, mdText, mdUrl, url, email, phone, offset, whole) => {
          if (mdUrl) return a(mdUrl.startsWith('/') ? this.config.apiUrl + mdUrl : mdUrl, mdText);
          if (url) {
            // la puntuación y las comillas escapadas del final de la oración no son parte del link
            const clean = url.replace(/(?:&quot;|&#39;|&gt;|[.,;:!?])+$/, '');
            return a(clean, clean) + url.slice(clean.length);
          }
          if (email) return a('mailto:' + email, email);
          if (phone) {
            const digits = phone.replace(/\D/g, '');
            if (digits.length < 9 || digits.length > 15) return m;  // no es un teléfono (fechas, rangos, etc.)
            const wa = /(whats\s?app|wsp|wpp)/i.test(whole.slice(Math.max(0, offset - 40), offset));
            if (wa && phone.includes('+')) return a('https://wa.me/' + digits, phone);
            return a('tel:' + (phone.includes('+') ? '+' : '') + digits, phone);
          }
          return m;
        })
        .replace(/(^|\n)[*-] /g, '$1• ')
        .replace(/(^|[^\w*])\*\*([^\s*](?:[^*\n]*[^\s*])?)\*\*/g, '$1<strong>$2</strong>')
        .replace(/(^|[^\w*])\*([^\s*](?:[^*\n]*[^\s*])?)\*/g, '$1<strong>$2</strong>')
        .replace(/\n/g, '<br>');
    }
  }

  // ─── Expose API ────────────────────────────────────────────
  window.Matriabot = {
    init: (config) => {
      if (window._matriabotInstance) window._matriabotInstance = null;
      window._matriabotInstance = new MatriabotWidget(config);
      return window._matriabotInstance;
    },
    open: () => window._matriabotInstance?.open(),
    close: () => window._matriabotInstance?.close(),
    toggle: () => window._matriabotInstance?.toggle(),
  };

})(window);
