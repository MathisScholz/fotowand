// WebSocket, der sich selbst wieder verbindet. Ohne Lebenszeichen wird neu aufgebaut.
const SILENCE = 15000;
export const LOGIN_NEEDED = 4401;

export function connect(url, onState, onStatus) {
  let socket = null;
  let delay = 1000;
  let watchdog = 0;
  let retry = 0;
  let stopped = false;

  function drop(code) {
    if (!socket) return;
    clearTimeout(watchdog);
    socket.onmessage = socket.onclose = null;
    socket.close();
    socket = null;
    if (stopped) return;
    if (code === LOGIN_NEEDED) {
      onStatus("login");
      return;
    }
    onStatus("offline");
    retry = setTimeout(open, delay);
    delay = Math.min(delay * 2, 5000);
  }

  function alive() {
    clearTimeout(watchdog);
    watchdog = setTimeout(() => drop(0), SILENCE);
  }

  function open() {
    socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${url}`);
    socket.onmessage = (event) => {
      alive();
      delay = 1000;
      onStatus("online");
      onState(JSON.parse(event.data));
    };
    socket.onclose = (event) => drop(event.code);
    alive();
  }

  open();
  return {
    send(message) {
      if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
    },
    stop() {
      stopped = true;
      clearTimeout(retry);
      drop(0);
    },
  };
}
