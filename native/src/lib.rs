//! Looks for small pictures on a screenshot, scored as OpenCV's `TM_CCOEFF_NORMED` does.
//!
//! A picture is looked for at half the size first, a sixteenth of the work, and only the spots that
//! come near there are scored at the size asked for. A picture that's there scores about as well at
//! half the size: see `DROP`.
//!
//! Called from Python (`farmbot/native.py`) through a C interface.

use std::slice;
use std::sync::OnceLock;

/// Bytes compared at once: rows are padded to a multiple of it.
const CHUNK: usize = 16;
/// How much less than at its own size a picture may score at half of it. On 30 screens of a phone the
/// most lost by a picture scoring 0.7 or more was 0.21, and 0.14 by all but one in a hundred.
const DROP: f64 = 0.22;
/// A picture's smaller side for the look at half the size: below it there's nothing left to see.
const SMALLEST: usize = 8;
/// Places scored together.
const ROW: usize = 64;
/// The most bytes in a picture: four sums of 32 bits each take a quarter of the products (`fast`).
const MOST: usize = 4 * (u32::MAX / (255 * 255)) as usize;
/// Fewer places than this are all scored at once.
const FEW: usize = 200;
/// A window with less variation than this (sum of squares) is flat: it's like nothing.
const FLAT: f64 = 1.0;

/// Pixels, their rows padded with zeros to whole chunks and one more.
struct Raster {
    width: usize,
    height: usize,
    channels: usize,
    stride: usize,
    pixels: Vec<u8>,
}

impl Raster {
    fn new(data: &[u8], width: usize, height: usize, channels: usize, row: usize) -> Self {
        let mut raster = Self::empty(width, height, channels);
        for (to, from) in raster
            .pixels
            .chunks_exact_mut(raster.stride)
            .zip(data.chunks(row))
        {
            to[..width * channels].copy_from_slice(&from[..width * channels]);
        }
        raster
    }

    fn empty(width: usize, height: usize, channels: usize) -> Self {
        let stride = (width * channels).next_multiple_of(CHUNK) + CHUNK;
        Self {
            width,
            height,
            channels,
            stride,
            pixels: vec![0; stride * height],
        }
    }

    fn row(&self, y: usize) -> &[u8] {
        &self.pixels[y * self.stride..][..self.width * self.channels]
    }

    /// At half the size: each pixel the average of four.
    fn half(&self) -> Self {
        let mut half = Self::empty(self.width / 2, self.height / 2, self.channels);
        let (bytes, step) = (half.width * half.channels, half.channels);
        for (y, to) in half.pixels.chunks_exact_mut(half.stride).enumerate() {
            let (above, below) = (self.row(2 * y), self.row(2 * y + 1));
            for (i, to) in to[..bytes].iter_mut().enumerate() {
                let left = i / step * 2 * step + i % step;
                let four = [
                    above[left],
                    above[left + step],
                    below[left],
                    below[left + step],
                ];
                *to = (four.iter().map(|&v| u16::from(v)).sum::<u16>() + 2 >> 2) as u8;
            }
        }
        half
    }
}

/// A screenshot, or part of one, ready to be looked at for any number of pictures.
pub struct Image {
    raster: Raster,
    /// Sums of all the pixels above and to the left, a plane per channel.
    sums: Vec<Vec<u32>>,
    /// The same of their squares, all channels together.
    squares: Vec<f64>,
    half: OnceLock<Box<Image>>,
}

impl Image {
    fn new(raster: Raster) -> Self {
        let (channels, across) = (raster.channels, raster.width + 1);
        let mut sums = vec![vec![0u32; across * (raster.height + 1)]; channels];
        let mut squares = vec![0f64; across * (raster.height + 1)];
        for y in 0..raster.height {
            let row = raster.row(y).chunks_exact(channels);
            for (c, sums) in sums.iter_mut().enumerate() {
                let (above, below) = sums[y * across..].split_at_mut(across);
                let mut line = 0u32;
                for ((pixel, above), below) in row.clone().zip(&above[1..]).zip(&mut below[1..]) {
                    line += u32::from(pixel[c]);
                    *below = above + line;
                }
            }
            let (above, below) = squares[y * across..].split_at_mut(across);
            let mut line = 0u32;
            for ((pixel, above), below) in row.zip(&above[1..]).zip(&mut below[1..]) {
                line += pixel
                    .iter()
                    .map(|&v| u32::from(v) * u32::from(v))
                    .sum::<u32>();
                *below = above + f64::from(line);
            }
        }
        Self {
            raster,
            sums,
            squares,
            half: OnceLock::new(),
        }
    }

    fn half(&self) -> &Image {
        self.half
            .get_or_init(|| Box::new(Image::new(self.raster.half())))
    }
}

/// A picture to look for.
struct Picture {
    raster: Raster,
    mean: [f64; 3],
    /// The root of its variation (sum of squares around the mean).
    spread: f64,
}

impl Picture {
    fn new(raster: Raster) -> Self {
        let (mut mean, mut square) = ([0f64; 3], 0f64);
        for y in 0..raster.height {
            for (i, &value) in raster.row(y).iter().enumerate() {
                mean[i % raster.channels] += f64::from(value);
                square += f64::from(value).powi(2);
            }
        }
        let area = (raster.width * raster.height) as f64;
        for m in &mut mean {
            *m /= area;
            square -= *m * *m * area;
        }
        Self {
            raster,
            mean,
            spread: square.max(0.0).sqrt(),
        }
    }
}

/// The part of an image looked at.
#[derive(Clone, Copy)]
struct Part {
    x: usize,
    y: usize,
    width: usize,
    height: usize,
}

/// The sum of the products of bytes.
trait Dot: Default {
    fn add(&mut self, a: &[u8; CHUNK], b: &[u8; CHUNK]);
    fn sum(self) -> u64;
}

#[derive(Default)]
struct Plain(u64);

impl Dot for Plain {
    #[inline(always)]
    fn add(&mut self, a: &[u8; CHUNK], b: &[u8; CHUNK]) {
        self.0 += u64::from(
            a.iter()
                .zip(b)
                .map(|(&a, &b)| u32::from(a) * u32::from(b))
                .sum::<u32>(),
        );
    }

    #[inline(always)]
    fn sum(self) -> u64 {
        self.0
    }
}

/// With the processor's own instructions for it. Used only once it's known to have them.
#[cfg(target_arch = "aarch64")]
mod fast {
    use std::arch::aarch64::*;
    use std::arch::{asm, is_aarch64_feature_detected};

    pub struct Fast(uint32x4_t);

    pub fn has() -> bool {
        is_aarch64_feature_detected!("dotprod")
    }

    impl Default for Fast {
        #[inline(always)]
        fn default() -> Self {
            Self(unsafe { vdupq_n_u32(0) })
        }
    }

    impl super::Dot for Fast {
        #[inline(always)]
        fn add(&mut self, a: &[u8; super::CHUNK], b: &[u8; super::CHUNK]) {
            // (its intrinsic, vdotq_u32, isn't in stable Rust)
            unsafe {
                let (a, b) = (vld1q_u8(a.as_ptr()), vld1q_u8(b.as_ptr()));
                asm!(".arch_extension dotprod", "udot {0:v}.4s, {1:v}.16b, {2:v}.16b",
                    inout(vreg) self.0, in(vreg) a, in(vreg) b, options(pure, nomem, nostack, preserves_flags));
            }
        }

        #[inline(always)]
        fn sum(self) -> u64 {
            unsafe { vaddlvq_u32(self.0) }
        }
    }
}

/// The scores of the places from (x, y) on along a row, as many as `scores` takes.
#[inline(always)]
fn score<const C: usize, D: Dot>(
    image: &Image,
    picture: &Picture,
    x: usize,
    y: usize,
    scores: &mut [f64],
) {
    let (screen, small) = (&image.raster, &picture.raster);
    let count = scores.len();
    assert!(x + count + small.width <= screen.width + 1 && y + small.height <= screen.height);
    let across = screen.width + 1;
    let area = (small.width * small.height) as f64;
    // A table's four corners of the windows, each for all the places.
    let (top, bottom) = (y * across + x, (y + small.height) * across + x);
    let corners = [bottom + small.width, bottom, top + small.width, top];
    let mut energy = [0f64; ROW];
    let mut alike = [0f64; ROW];
    let (energy, alike) = (&mut energy[..count], &mut alike[..count]);
    let [a, b, c, d] = corners.map(|at| &image.squares[at..at + count]);
    for i in 0..count {
        energy[i] = (a[i] - b[i]) - (c[i] - d[i]);
    }
    for (sums, mean) in image.sums.iter().zip(picture.mean) {
        let [a, b, c, d] = corners.map(|at| &sums[at..at + count]);
        for i in 0..count {
            let sum = f64::from((a[i] - b[i]) - (c[i] - d[i]));
            energy[i] -= sum * sum / area;
            alike[i] -= sum * mean;
        }
    }
    let chunks = (small.width * C).div_ceil(CHUNK);
    for i in 0..count {
        let mut dot = D::default();
        for row in 0..small.height {
            let (from, to) = ((y + row) * screen.stride + (x + i) * C, row * small.stride);
            for chunk in (0..chunks).map(|chunk| chunk * CHUNK) {
                // SAFETY: the picture lies within the image (asserted above), and both have a chunk to
                // spare at the end of every row.
                unsafe {
                    dot.add(
                        &*screen.pixels.as_ptr().add(from + chunk).cast(),
                        &*small.pixels.as_ptr().add(to + chunk).cast(),
                    );
                }
            }
        }
        alike[i] += dot.sum() as f64;
    }
    for i in 0..count {
        scores[i] = if energy[i] < FLAT {
            0.0
        } else {
            alike[i] / (energy[i].sqrt() * picture.spread)
        };
    }
}

/// Calls `found(score, x, y)` for each of the places from (x, y) on, `count` of them, along a row.
#[inline(always)]
fn along<const C: usize, D: Dot>(
    image: &Image,
    picture: &Picture,
    (x, y): (usize, usize),
    count: usize,
    mut found: impl FnMut(f64, usize),
) {
    let mut scores = [0f64; ROW];
    for from in (0..count).step_by(ROW) {
        let scores = &mut scores[..ROW.min(count - from)];
        score::<C, D>(image, picture, x + from, y, scores);
        for (i, &score) in scores.iter().enumerate() {
            found(score, from + i);
        }
    }
}

/// The spots, best first, where the picture comes near `bar` at half the size: at most one in each
/// 3 by 3 places there. As (score, x, y).
#[inline(always)]
fn spots<const C: usize, D: Dot>(
    image: &Image,
    part: Part,
    picture: &Picture,
    bar: f64,
) -> Vec<(f64, usize, usize)> {
    let (image, picture) = (image.half(), Picture::new(picture.raster.half()));
    let part = Part {
        x: part.x / 2,
        y: part.y / 2,
        width: part.width / 2,
        height: part.height / 2,
    };
    if picture.spread * picture.spread < FLAT {
        return Vec::new();
    }
    let (wide, high) = (
        part.width - picture.raster.width + 1,
        part.height - picture.raster.height + 1,
    );
    let mut scores = vec![0f64; wide * high];
    let mut near = Vec::new();
    for y in 0..high {
        along::<C, D>(image, &picture, (part.x, part.y + y), wide, |score, x| {
            scores[y * wide + x] = score;
            if score >= bar {
                near.push(y * wide + x);
            }
        });
    }
    let mut spots = Vec::new();
    for i in near {
        let score = scores[i];
        let (x, y) = (i % wide, i / wide);
        let best = (y.saturating_sub(1)..high.min(y + 2))
            .flat_map(|y| &scores[y * wide + x.saturating_sub(1)..y * wide + wide.min(x + 2)])
            .all(|&other| other <= score);
        if best {
            spots.push((score, x, y));
        }
    }
    spots.sort_by(|a, b| b.0.total_cmp(&a.0));
    spots
}

/// Calls `found(score, x, y)` for every place that scores `bar` or more; it gives the bar from there on.
#[inline(always)]
fn scan<const C: usize, D: Dot>(
    image: &Image,
    part: Part,
    picture: &Picture,
    mut bar: f64,
    found: &mut impl FnMut(f64, usize, usize) -> f64,
) {
    let small = &picture.raster;
    if picture.spread * picture.spread < FLAT
        || small.width > part.width
        || small.height > part.height
    {
        return;
    }
    let (wide, high) = (part.width - small.width + 1, part.height - small.height + 1);
    if wide * high < FEW || small.width.min(small.height) < SMALLEST {
        for y in 0..high {
            along::<C, D>(image, picture, (part.x, part.y + y), wide, |score, x| {
                if score >= bar {
                    bar = found(score, x, y);
                }
            });
        }
        return;
    }
    // Two spots near each other share places: each is found once.
    let mut seen = vec![0u64; (wide * high).div_ceil(64)];
    for (near, sx, sy) in spots::<C, D>(image, part, picture, bar - DROP) {
        if near < bar - DROP {
            return; // the bar has gone up since, and the rest are worse
        }
        for y in (2 * sy).saturating_sub(2)..high.min(2 * sy + 4) {
            let left = (2 * sx).saturating_sub(2);
            along::<C, D>(
                image,
                picture,
                (part.x + left, part.y + y),
                wide.min(2 * sx + 4) - left,
                |score, x| {
                    let (x, at) = (left + x, y * wide + left + x);
                    if score >= bar && seen[at / 64] >> (at % 64) & 1 == 0 {
                        seen[at / 64] |= 1 << (at % 64);
                        bar = found(score, x, y);
                    }
                },
            );
        }
    }
}

#[inline(always)]
fn scan_any<D: Dot>(
    image: &Image,
    part: Part,
    picture: &Picture,
    bar: f64,
    found: &mut impl FnMut(f64, usize, usize) -> f64,
) {
    match image.raster.channels {
        1 => scan::<1, D>(image, part, picture, bar, found),
        _ => scan::<3, D>(image, part, picture, bar, found),
    }
}

/// SAFETY: only where `fast::has()`.
#[cfg(target_arch = "aarch64")]
#[target_feature(enable = "dotprod")]
unsafe fn scan_fast(
    image: &Image,
    part: Part,
    picture: &Picture,
    bar: f64,
    found: &mut impl FnMut(f64, usize, usize) -> f64,
) {
    scan_any::<fast::Fast>(image, part, picture, bar, found);
}

fn look(
    image: &Image,
    part: Part,
    picture: &Picture,
    bar: f64,
    mut found: impl FnMut(f64, usize, usize) -> f64,
) {
    #[cfg(target_arch = "aarch64")]
    if fast::has() {
        // SAFETY: just checked.
        return unsafe { scan_fast(image, part, picture, bar, &mut found) };
    }
    scan_any::<Plain>(image, part, picture, bar, &mut found);
}

/// A place found.
#[repr(C)]
pub struct Hit {
    score: f64,
    x: i32,
    y: i32,
}

/// Pixels as Python hands them over: rows `row` bytes apart, `channels` (1 or 3) bytes a pixel.
#[repr(C)]
pub struct Pixels {
    data: *const u8,
    row: usize,
    width: u32,
    height: u32,
    channels: u32,
}

impl Pixels {
    /// SAFETY: `data` must hold what the other fields say.
    unsafe fn raster(&self) -> Raster {
        let (width, height, channels) = (
            self.width as usize,
            self.height as usize,
            self.channels as usize,
        );
        assert!(width > 0 && height > 0 && (channels == 1 || channels == 3));
        let length = self.row * (height - 1) + width * channels;
        Raster::new(
            unsafe { slice::from_raw_parts(self.data, length) },
            width,
            height,
            channels,
            self.row,
        )
    }
}

/// SAFETY: as `Pixels::raster`. The image is freed with `cocfarm_image_free`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn cocfarm_image(pixels: &Pixels) -> *mut Image {
    Box::into_raw(Box::new(Image::new(unsafe { pixels.raster() })))
}

/// SAFETY: `image` comes from `cocfarm_image` and isn't used again.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn cocfarm_image_free(image: *mut Image) {
    drop(unsafe { Box::from_raw(image) });
}

/// SAFETY: as `Pixels::raster`.
unsafe fn picture(image: &Image, pixels: &Pixels) -> Picture {
    let raster = unsafe { pixels.raster() };
    assert_eq!(raster.channels, image.raster.channels);
    assert!(raster.width * raster.height * raster.channels <= MOST);
    Picture::new(raster)
}

fn part(image: &Image, area: &[u32; 4]) -> Part {
    let [x, y, width, height] = area.map(|v| v as usize);
    assert!(x + width <= image.raster.width && y + height <= image.raster.height);
    Part {
        x,
        y,
        width,
        height,
    }
}

/// The places in `area` (x, y, width, height) found to score `bar` or more: how many there are, of
/// which the first `room` are written to `hits`.
///
/// SAFETY: as `Pixels::raster`, and `hits` has room for `room`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn cocfarm_hits(
    image: &Image,
    area: &[u32; 4],
    pixels: &Pixels,
    bar: f64,
    hits: *mut Hit,
    room: usize,
) -> usize {
    let picture = unsafe { picture(image, pixels) };
    let mut count = 0;
    look(image, part(image, area), &picture, bar, |score, x, y| {
        if count < room {
            unsafe {
                hits.add(count).write(Hit {
                    score,
                    x: x as i32,
                    y: y as i32,
                })
            };
        }
        count += 1;
        bar
    });
    count
}

/// The best place in `area`, if it scores more than `floor`; else `floor` itself, at (-1, -1).
///
/// SAFETY: as `Pixels::raster`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn cocfarm_best(
    image: &Image,
    area: &[u32; 4],
    pixels: &Pixels,
    floor: f64,
    best: &mut Hit,
) {
    let picture = unsafe { picture(image, pixels) };
    *best = Hit {
        score: floor,
        x: -1,
        y: -1,
    };
    look(image, part(image, area), &picture, floor, |score, x, y| {
        if score > best.score {
            *best = Hit {
                score,
                x: x as i32,
                y: y as i32,
            };
        }
        best.score
    });
}
