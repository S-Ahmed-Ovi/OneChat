/** Widget styles, injected into the shadow root (the host page's CSS cannot reach in, ours cannot leak out).
 * Values come from the OneChat tokens (design/styleguide); the tenant sets --oc-brand / --oc-on-brand / --oc-link. */
export const CSS = `
:host{all:initial;position:fixed;z-index:2147483000;bottom:20px;right:20px;left:auto;
--oc-brand:#A8156A;--oc-on-brand:#fff;--oc-link:#A8156A;
--oc-brand-hover:color-mix(in srgb,var(--oc-brand) 86%,#000);
--oc-brand-soft:color-mix(in srgb,var(--oc-brand) 9%,#fff);
--oc-brand-line:color-mix(in srgb,var(--oc-brand) 38%,#DEDAE0);
--oc-bg:#FBFAFB;--oc-surface:#fff;--oc-sunken:#F6F4F6;--oc-ink:#18161C;--oc-ink-2:#57525D;--oc-ink-3:#6F6974;
--oc-line:#DEDAE0;--oc-line-subtle:#EDEAEE;--oc-focus:#C42E87;--oc-danger:#C2410C;--oc-danger-soft:#FEF1EC;
--oc-font:"Instrument Sans","Anek Bangla","Noto Sans Bengali",ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;
--oc-mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,monospace;
--oc-e2:0 1px 2px rgba(24,22,28,.06),0 6px 16px -6px rgba(24,22,28,.18);
--oc-e3:0 2px 4px rgba(24,22,28,.06),0 18px 40px -12px rgba(24,22,28,.28);
--oc-spring:cubic-bezier(.34,1.36,.64,1);--oc-out:cubic-bezier(.2,.8,.2,1)}
:host(.oc-left){right:auto;left:20px}
*{box-sizing:border-box;min-width:0}
[hidden]{display:none!important}
.oc-root{font:400 14px/20px var(--oc-font);color:var(--oc-ink);-webkit-font-smoothing:antialiased;text-align:left}
.oc-root[lang=bn]{font-size:15px;line-height:24px}
.oc-i{width:20px;height:20px;flex:none;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round}
.oc-i.sm{width:16px;height:16px}.oc-i.lg{width:28px;height:28px}
button{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--oc-focus);outline-offset:2px}
.oc-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}

.oc-launch{all:unset;cursor:pointer;width:56px;height:56px;border-radius:18px;background:var(--oc-brand);color:var(--oc-on-brand);
display:grid;place-items:center;box-shadow:var(--oc-e2);transition:transform .2s var(--oc-spring),background .15s}
.oc-launch:hover{transform:translateY(-2px);background:var(--oc-brand-hover)}.oc-launch:active{transform:scale(.96)}
.oc-launch:focus-visible{outline:2px solid var(--oc-focus);outline-offset:3px}
.oc-launch[aria-expanded=true]{display:none}

.oc-panel{position:fixed;bottom:20px;right:20px;width:min(400px,calc(100vw - 40px));height:min(640px,calc(100vh - 40px));
display:flex;flex-direction:column;background:var(--oc-surface);border:1px solid var(--oc-line);border-radius:20px;
box-shadow:var(--oc-e3);overflow:hidden;transform-origin:bottom right;animation:oc-in .28s var(--oc-spring)}
:host(.oc-left) .oc-panel{right:auto;left:20px;transform-origin:bottom left}
.oc-panel.oc-inline{position:relative;bottom:auto;right:auto;left:auto;width:100%;height:100%;animation:none}
@keyframes oc-in{from{opacity:0;transform:translateY(12px) scale(.97)}to{opacity:1;transform:none}}

.oc-head{display:flex;align-items:center;gap:12px;padding:12px 10px 12px 14px;background:var(--oc-brand);color:var(--oc-on-brand);flex:none}
.oc-av{width:36px;height:36px;border-radius:10px;background:color-mix(in srgb,var(--oc-on-brand) 16%,transparent);display:grid;place-items:center;flex:none;overflow:hidden;font-weight:600;font-size:16px}
.oc-av img{width:100%;height:100%;object-fit:cover}
.oc-title{display:grid;flex:1;line-height:1.25}
.oc-title b{font-size:15px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.oc-title span{font-size:12.5px;opacity:.88}
.oc-ib{all:unset;cursor:pointer;min-width:32px;height:32px;display:grid;place-items:center;border-radius:8px;transition:background .15s;font-size:12.5px;font-weight:600}
.oc-ib.oc-lang{padding:0 8px}
.oc-ib:hover{background:color-mix(in srgb,var(--oc-on-brand) 16%,transparent)}
.oc-ib:focus-visible{outline:2px solid currentColor;outline-offset:-2px}

.oc-log{flex:1;overflow-y:auto;overscroll-behavior:contain;padding:16px;display:flex;flex-direction:column;gap:12px;background:var(--oc-bg);scroll-behavior:smooth}
.oc-msg{max-width:88%;padding:10px 13px;border-radius:16px;overflow-wrap:anywhere}
.oc-bot{background:var(--oc-surface);border:1px solid var(--oc-line-subtle);border-bottom-left-radius:5px;align-self:flex-start}
.oc-me{background:var(--oc-brand-soft);border-bottom-right-radius:5px;align-self:flex-end;white-space:pre-wrap}
.oc-notice{background:var(--oc-danger-soft);border-color:transparent}
.oc-body p{margin:0}.oc-body p+p,.oc-body p+ul,.oc-body p+ol,.oc-body ul+p,.oc-body ol+p,.oc-body .oc-table,.oc-body .oc-pre{margin-top:8px}
.oc-body ul,.oc-body ol{margin:0;padding-left:20px}.oc-body li+li{margin-top:2px}
.oc-body .oc-h{font-weight:600}
.oc-link{color:var(--oc-link);text-decoration:underline;text-underline-offset:2px}
.oc-code{font-family:var(--oc-mono);font-size:.88em;background:var(--oc-sunken);border-radius:4px;padding:1px 4px}
.oc-pre{margin:0;background:var(--oc-sunken);border-radius:8px;padding:10px;overflow-x:auto;font:12.5px/18px var(--oc-mono)}
.oc-table{overflow-x:auto}.oc-table table{border-collapse:collapse;font-size:13px}
.oc-table th,.oc-table td{border:1px solid var(--oc-line);padding:4px 8px;text-align:left;vertical-align:top}
.oc-table th{background:var(--oc-sunken);font-weight:600}
.oc-cite{all:unset;cursor:pointer;display:inline-grid;place-items:center;min-width:16px;height:16px;padding:0 3px;margin:0 1px;border-radius:4px;
font-size:10.5px;line-height:1;font-weight:600;vertical-align:2px;background:var(--oc-brand-soft);color:var(--oc-ink)}
.oc-cite:focus-visible{outline:2px solid var(--oc-focus)}
.oc-streaming>:last-child::after,.oc-streaming:empty::after{content:"";display:inline-block;width:7px;height:1.05em;margin-left:2px;vertical-align:-2px;background:var(--oc-brand);border-radius:1px;animation:oc-blink 1s steps(1) infinite}
@keyframes oc-blink{50%{opacity:0}}
.oc-status{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--oc-ink-2);align-self:flex-start;padding:2px 4px}
.oc-status i{width:6px;height:6px;border-radius:50%;background:var(--oc-brand);animation:oc-pulse 1.2s ease-in-out infinite}
.oc-status i:nth-child(2){animation-delay:.15s}.oc-status i:nth-child(3){animation-delay:.3s}
@keyframes oc-pulse{0%,100%{opacity:.3}50%{opacity:1}}

.oc-srcs{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.oc-src{display:inline-flex;align-items:center;gap:6px;max-width:100%;height:26px;padding:0 9px;border-radius:7px;border:1px solid var(--oc-line);
background:var(--oc-bg);font-size:12px;color:var(--oc-ink-2);text-decoration:none;white-space:nowrap}
.oc-src span{overflow:hidden;text-overflow:ellipsis}
.oc-src b{font-weight:600;color:var(--oc-ink)}
a.oc-src:hover{border-color:var(--oc-ink-3);color:var(--oc-ink)}
.oc-src.oc-flash{border-color:var(--oc-brand);box-shadow:0 0 0 2px var(--oc-brand-soft)}
.oc-acts{display:flex;gap:2px;margin:6px 0 0 -6px;align-items:center}
.oc-acts button{all:unset;cursor:pointer;width:30px;height:30px;display:grid;place-items:center;border-radius:7px;color:var(--oc-ink-3);transition:background .15s,color .15s}
.oc-acts button:hover{background:var(--oc-sunken);color:var(--oc-ink)}
.oc-acts button[aria-pressed=true]{color:var(--oc-ink);background:var(--oc-sunken)}
.oc-acts button:focus-visible{outline:2px solid var(--oc-focus)}
.oc-acts small{font-size:12px;color:var(--oc-ink-2);margin-left:6px}

.oc-sugs{display:flex;flex-wrap:wrap;gap:6px;padding:0 16px 12px;background:var(--oc-bg);flex:none}
.oc-sugs button{all:unset;cursor:pointer;font-size:13px;line-height:18px;padding:6px 11px;border-radius:999px;border:1px solid var(--oc-brand-line);background:var(--oc-surface);transition:background .15s}
.oc-sugs button:hover{background:var(--oc-brand-soft)}
.oc-sugs button:focus-visible{outline:2px solid var(--oc-focus)}

.oc-comp{display:flex;gap:8px;align-items:flex-end;padding:10px 10px 10px 14px;border-top:1px solid var(--oc-line-subtle);background:var(--oc-surface);flex:none}
.oc-comp textarea{all:unset;flex:1;height:38px;box-sizing:border-box;font-size:16px;line-height:24px;color:var(--oc-ink);padding:7px 0;max-height:120px;overflow-y:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.oc-comp textarea::placeholder{color:var(--oc-ink-3)}
.oc-send{all:unset;cursor:pointer;width:38px;height:38px;border-radius:10px;display:grid;place-items:center;background:var(--oc-brand);color:var(--oc-on-brand);transition:background .15s,transform 80ms;flex:none}
.oc-send:hover{background:var(--oc-brand-hover)}.oc-send:active{transform:scale(.95)}
.oc-send[aria-disabled=true]{opacity:.45;cursor:default}
.oc-send:focus-visible{outline:2px solid var(--oc-focus);outline-offset:2px}
.oc-foot{text-align:center;font-size:11.5px;color:var(--oc-ink-3);padding:0 0 8px;background:var(--oc-surface);flex:none}
.oc-foot a{color:inherit}

@media (max-width:480px){
  :host,:host(.oc-left){bottom:16px;right:16px;left:auto}
  :host(.oc-left){right:auto;left:16px}
  .oc-panel:not(.oc-inline){inset:0;width:100%;height:100%;height:100dvh;border-radius:0;border:0;animation-name:oc-up;
    padding-left:env(safe-area-inset-left);padding-right:env(safe-area-inset-right)}
  .oc-panel:not(.oc-inline) .oc-head{padding-top:calc(12px + env(safe-area-inset-top))}
  .oc-panel:not(.oc-inline) .oc-foot,.oc-panel:not(.oc-inline) .oc-comp:last-child{padding-bottom:calc(8px + env(safe-area-inset-bottom))}
  @keyframes oc-up{from{transform:translateY(24px);opacity:0}to{transform:none;opacity:1}}
}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
`;
