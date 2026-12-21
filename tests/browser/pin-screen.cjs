// The screen the tests of pins on pictures draw in the browser
// (page.evaluate): an app's rooms, labels and a socket near the middle;
// `shift` pushes it all down under a new header, `socket` keeps the socket.
// A PNG data URL.
module.exports = function drawScreen({ shift, socket }) {
  const c = document.createElement('canvas');
  c.width = 600;
  c.height = 1200 + shift;
  const g = c.getContext('2d');
  g.fillStyle = '#fff';
  g.fillRect(0, 0, c.width, c.height);
  if (shift) { g.fillStyle = '#234'; g.fillRect(0, 0, 600, shift); }
  g.translate(0, shift);
  g.font = '28px sans-serif';
  const rooms = [['Hall', 20, 40, 260, 300], ['Kitchen', 300, 40, 280, 300], ['Bedroom', 20, 380, 560, 420], ['Bath', 20, 840, 270, 320]];
  for (const [name, x, y, w, h] of rooms) {
    g.strokeStyle = '#333'; g.lineWidth = 6; g.strokeRect(x, y, w, h);
    g.fillStyle = '#555'; g.fillText(name, x + 16, y + 40);
  }
  for (let i = 0; i < 12; i++) { g.fillStyle = `hsl(${i * 30},60%,60%)`; g.fillRect(40 + (i % 6) * 90, 200 + Math.floor(i / 6) * 60, 30, 30); }
  if (socket) {
    g.fillStyle = '#c33'; g.beginPath(); g.arc(420, 600, 26, 0, 7); g.fill();
    g.fillStyle = '#fff'; g.fillRect(410, 590, 6, 20); g.fillRect(424, 590, 6, 20);
    g.fillStyle = '#c33'; g.fillText('Socket 7', 370, 660);
  }
  return c.toDataURL('image/png');
}
