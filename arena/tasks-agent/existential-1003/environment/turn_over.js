// An OpenCode plugin. When the history is summed up, OpenCode tells the agent to go on, even one that had just finished its
// turn, which would then decide twice. This keeps that message for an agent that was still at work.
export const TurnOver = async ({ client }) => ({
  "experimental.compaction.autocontinue": async ({ sessionID, message }, output) => {
    const { data } = await client.session.messages({ path: { id: sessionID } })
    // `message` is the request for the summary; what came before it is where the agent stood.
    const last = data[data.findIndex((m) => m.info.id === message.id) - 1]
    // As OpenCode itself tells that a turn is over.
    const over =
      last?.info.role === "assistant" &&
      last.info.finish &&
      !["tool-calls", "unknown"].includes(last.info.finish) &&
      !last.parts.some((p) => p.type === "tool")
    if (over) output.enabled = false
    console.log(`summed up ${over ? "after" : "during"} a turn`)
  },
})
