#![cfg_attr(not(test), no_std)]

#[cfg(not(test))]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}

const PROOF_PREFIX: &[u8] = b"blog-comment-pow-v1\x00";
const MAX_TOKEN_LEN: usize = 512;

const H0: [u32; 8] = [
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
];

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

fn compress(state: &mut [u32; 8], data: &[u8], offset: usize) {
    let mut w = [0u32; 64];
    let mut i = 0;
    while i < 16 {
        let j = offset + i * 4;
        w[i] = u32::from_be_bytes([data[j], data[j + 1], data[j + 2], data[j + 3]]);
        i += 1;
    }
    while i < 64 {
        let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
        let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16]
            .wrapping_add(s0)
            .wrapping_add(w[i - 7])
            .wrapping_add(s1);
        i += 1;
    }

    let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = *state;
    let mut r = 0;
    while r < 64 {
        let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
        let ch = (e & f) ^ (!e & g);
        let t1 = h
            .wrapping_add(s1)
            .wrapping_add(ch)
            .wrapping_add(K[r])
            .wrapping_add(w[r]);
        let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
        let maj = (a & b) ^ (a & c) ^ (b & c);
        let t2 = s0.wrapping_add(maj);

        h = g;
        g = f;
        f = e;
        e = d.wrapping_add(t1);
        d = c;
        c = b;
        b = a;
        a = t1.wrapping_add(t2);
        r += 1;
    }

    state[0] = state[0].wrapping_add(a);
    state[1] = state[1].wrapping_add(b);
    state[2] = state[2].wrapping_add(c);
    state[3] = state[3].wrapping_add(d);
    state[4] = state[4].wrapping_add(e);
    state[5] = state[5].wrapping_add(f);
    state[6] = state[6].wrapping_add(g);
    state[7] = state[7].wrapping_add(h);
}

struct Solver {
    base_state: [u32; 8],
    tail: [u8; 128],
    rem_len: usize,
    tail_blocks: usize,
    difficulty: u8,
}

impl Solver {
    const fn empty() -> Self {
        Self {
            base_state: H0,
            tail: [0; 128],
            rem_len: 0,
            tail_blocks: 1,
            difficulty: 0,
        }
    }

    fn init(&mut self, token: &[u8], difficulty: u8) -> bool {
        if token.is_empty() || token.len() > MAX_TOKEN_LEN || difficulty == 0 {
            return false;
        }
        let mut i = 0;
        while i < token.len() {
            if token[i] >= 0x80 {
                return false;
            }
            i += 1;
        }

        let mut msg = [0u8; PROOF_PREFIX.len() + MAX_TOKEN_LEN];
        msg[..PROOF_PREFIX.len()].copy_from_slice(PROOF_PREFIX);
        msg[PROOF_PREFIX.len()..PROOF_PREFIX.len() + token.len()].copy_from_slice(token);
        let prefix_len = PROOF_PREFIX.len() + token.len();
        let full_bytes = prefix_len & !63;
        let rem_len = prefix_len - full_bytes;

        let mut base = H0;
        let mut off = 0;
        while off < full_bytes {
            compress(&mut base, &msg, off);
            off += 64;
        }

        let tail_data_len = rem_len + 4;
        let tail_blocks = if tail_data_len + 9 <= 64 { 1 } else { 2 };
        let tail_bytes = tail_blocks * 64;
        self.tail = [0; 128];
        self.tail[..rem_len].copy_from_slice(&msg[full_bytes..prefix_len]);
        self.tail[tail_data_len] = 0x80;
        let total_bits = ((prefix_len + 4) as u64) * 8;
        self.tail[tail_bytes - 8..tail_bytes].copy_from_slice(&total_bits.to_be_bytes());

        self.base_state = base;
        self.rem_len = rem_len;
        self.tail_blocks = tail_blocks;
        self.difficulty = difficulty;
        true
    }

    fn search(&mut self, start: u32, count: u32) -> Option<u32> {
        let full_words = usize::from(self.difficulty / 32);
        let rem_bits = self.difficulty % 32;
        let mut offset = 0;
        while offset < count {
            let Some(nonce) = start.checked_add(offset) else {
                break;
            };
            self.tail[self.rem_len..self.rem_len + 4].copy_from_slice(&nonce.to_be_bytes());
            let mut h = self.base_state;
            compress(&mut h, &self.tail, 0);
            if self.tail_blocks == 2 {
                compress(&mut h, &self.tail, 64);
            }

            let mut z = 0;
            while z < full_words && h[z] == 0 {
                z += 1;
            }
            if z == full_words && (rem_bits == 0 || (h[full_words] >> (32 - rem_bits)) == 0) {
                return Some(nonce);
            }
            offset += 1;
        }
        None
    }
}

static mut TOKEN_BUF: [u8; MAX_TOKEN_LEN] = [0; MAX_TOKEN_LEN];
static mut SOLVER: Solver = Solver::empty();

#[unsafe(no_mangle)]
pub extern "C" fn token_ptr() -> *mut u8 {
    core::ptr::addr_of_mut!(TOKEN_BUF).cast()
}

#[unsafe(no_mangle)]
pub extern "C" fn init(token_len: usize, difficulty: u8) -> u32 {
    if token_len > MAX_TOKEN_LEN {
        return 0;
    }

    let token = unsafe { &(&*core::ptr::addr_of!(TOKEN_BUF))[..token_len] };
    let solver = unsafe { &mut *core::ptr::addr_of_mut!(SOLVER) };
    u32::from(solver.init(token, difficulty))
}

#[unsafe(no_mangle)]
pub extern "C" fn search(start: u32, count: u32) -> f64 {
    let solver = unsafe { &mut *core::ptr::addr_of_mut!(SOLVER) };
    match solver.search(start, count) {
        Some(nonce) => f64::from(nonce),
        None => -1.0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn new_solver(token: &str, difficulty: u8) -> Solver {
        let mut solver = Solver::empty();
        assert!(solver.init(token.as_bytes(), difficulty));
        solver
    }

    #[test]
    fn matches_python_v1_vectors() {
        let mut solver = new_solver("test-token", 13);
        assert_eq!(solver.search(1137, 1), None);
        assert_eq!(solver.search(1137, 2), Some(1138));
        assert_eq!(new_solver("test-token", 14).search(1138, 1), None);
        assert_eq!(new_solver("pow-test", 16).search(141180, 1), Some(141180));
        assert_eq!(
            new_solver(&"pow-test".repeat(35), 20).search(140_000, 1_000),
            Some(140533)
        );
    }

    #[test]
    fn search_does_not_wrap() {
        let mut solver = new_solver("test-token", 13);
        assert_eq!(solver.search(u32::MAX, 1139), solver.search(u32::MAX, 1));
    }

    #[test]
    fn rejects_invalid_inputs() {
        let mut solver = Solver::empty();
        assert!(!solver.init(b"", 16));
        assert!(!solver.init(b"test", 0));
        assert!(!solver.init("你好".as_bytes(), 16));
        assert!(!solver.init(&[b'a'; MAX_TOKEN_LEN + 1], 16));
    }
}
