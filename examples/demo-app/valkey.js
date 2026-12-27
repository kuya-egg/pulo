// The two Valkey commands this app needs don't justify a client library.
import net from 'node:net'

export function valkey(...words) {
  const { hostname, port } = new URL(process.env.REDIS_URL)
  const request = `*${words.length}\r\n` + words.map(w => `$${Buffer.byteLength(w)}\r\n${w}\r\n`).join('')
  return new Promise((resolve, reject) => {
    const socket = net.connect(Number(port), hostname, () => socket.write(request))
    let reply = ''
    socket.setTimeout(2000, () => socket.destroy(new Error('Valkey did not answer')))
    socket.on('error', reject)
    socket.on('close', () => reject(new Error('Valkey closed the connection')))
    socket.on('data', part => {
      reply += part
      if (!reply.endsWith('\r\n')) return
      // "+PONG" or ":5"; a leading "-" is an error.
      reply.startsWith('-') ? reject(new Error(reply.trim())) : resolve(reply.slice(1).trim())
      socket.end()
    })
  })
}
