#!/usr/bin/env node
'use strict'

const fs = require('fs')
const path = require('path')
const process = require('process');
const argv = process.argv


const library = argv.map((arg) => {

    // skip non SVG files
    if (!arg.includes('.svg'))
        return;

    const title = path.basename(arg, '.svg').replace(/-/g, ' ')
    console.log('Add to library', title);

    const svgBuffer = fs.readFileSync(arg)
    const svg = svgBuffer.toString()
    const image = 'data:image/svg+xml;base64,' + Buffer.from(svg).toString('base64')
    // Use simple `data` field with data URI (more compatible with draw.io library files)
    // Preserve aspect ratio by computing width/height from viewBox or width/height attrs
    let w = 80, h = 80

    // Try viewBox first: 'minX minY width height'
    const vbMatch = svg.match(/viewBox\s*=\s*"([^"]+)"/i)
    if (vbMatch) {
        const parts = vbMatch[1].trim().split(/\s+/).map(Number)
        if (parts.length === 4 && parts[2] > 0 && parts[3] > 0) {
            const vbW = parts[2], vbH = parts[3]
            h = Math.max(1, Math.round(w * vbH / vbW))
        }
    } else {
        // Fallback to explicit width/height attributes (may include units)
        const widthMatch = svg.match(/width\s*=\s*"([\d.]+)(?:px)?"/i)
        const heightMatch = svg.match(/height\s*=\s*"([\d.]+)(?:px)?"/i)
        if (widthMatch && heightMatch) {
            const svgW = parseFloat(widthMatch[1])
            const svgH = parseFloat(heightMatch[1])
            if (svgW > 0 && svgH > 0) {
                h = Math.max(1, Math.round(w * svgH / svgW))
            }
        }
    }

    return { title, data: image, w: w, h: h, aspect: 'fixed' }
})

// remove skipped (null) entries
const cleanLibrary = library.filter(x => x);

fs.writeFileSync(argv[3], '<mxlibrary>' + JSON.stringify(cleanLibrary) + '</mxlibrary>')
console.log('Generate library: ', argv[3]);
