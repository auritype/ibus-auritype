use super::{RenderError, Renderer};

pub fn probe() -> Result<Box<dyn Renderer>, RenderError> {
    Err(RenderError::Unsupported("skia-gl backend not built"))
}
