/** A wrong password is a 401 from /login. It is not an expired session, so it never says "Session expired". */
export const INVALID_CREDENTIALS_MESSAGE = "Invalid email or password.";

export async function parseLoginResponse<T>(res: Response, parse: (res: Response) => Promise<T>): Promise<T> {
  if (res.status === 401) throw new Error(INVALID_CREDENTIALS_MESSAGE);
  return parse(res);
}
