// Installed by Plotly after both scenes are ready. Reflect completed camera
// changes only. A relayout echoes its own event on the destination scene.
(function () {
    const graph = document.getElementById('{plot_id}');
    if (graph.layout.meta.focus_mode !== 'paired') return;
    let applying = false;
    graph.on('plotly_relayout', async function (event) {
        if (applying) return;
        const source = ['scene', 'scene2'].find(name =>
            Object.keys(event).some(k => k === name + '.camera' || k.startsWith(name + '.camera.')));
        if (!source) return;
        const destination = source === 'scene' ? 'scene2' : 'scene';
        const camera = graph.layout[source].camera;
        applying = true;
        try {
            await Plotly.relayout(graph, {[destination + '.camera']: JSON.parse(JSON.stringify(camera))});
        } finally {
            applying = false;
        }
    });
})();
